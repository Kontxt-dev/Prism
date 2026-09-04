from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from app.core.enums import IndexStatus
from app.core.logging import get_logger
from app.core.paths import normalize_agent_host_path
from app.intelligence.dependencies import get_intelligence_repository
from app.intelligence.reconcile import IndexReconcileService
from app.intelligence.services import IngestService, ScanService
from app.repositories.project_repository import ProjectRepository
from app.schemas.intelligence import ProjectResponse

logger = get_logger(__name__)


def _touch_project(project) -> None:
    project.updated_at = datetime.now(UTC)


class ProjectService:
    def __init__(self, project_repository: ProjectRepository) -> None:
        self._projects = project_repository

    async def _project_response(self, project) -> ProjectResponse:
        await self._projects.session.refresh(project)
        return ProjectResponse.from_project(project)

    async def create_project(
        self,
        *,
        user_id: UUID,
        name: str,
        root_path: str,
        host_root_path: str | None,
        source,
    ):
        from pathlib import Path

        from app.config import settings
        from app.core.enums import ProjectSource

        normalized_root = str(Path(root_path).resolve())
        existing = await self._projects.get_by_root_path(user_id, normalized_root)
        if existing is not None:
            from app.core.exceptions import ConflictError

            raise ConflictError(f"Project already connected at {normalized_root}")

        if source == ProjectSource.MANUAL and not Path(normalized_root).is_dir():
            workspace_root = Path(settings.workspace_mount_path)
            if workspace_root.is_dir() and normalized_root.startswith(str(workspace_root.resolve())):
                pass
            else:
                from app.core.exceptions import ValidationError

                raise ValidationError(f"Directory does not exist: {normalized_root}")

        from app.db.models.project import Project

        project = Project(
            user_id=user_id,
            name=name.strip(),
            root_path=normalized_root,
            host_root_path=host_root_path,
            source=source.value,
            index_status="indexing_structural",
        )
        project = await self._projects.add(project)

        get_intelligence_repository().ensure_project(str(project.id))
        logger.info("project.created", project_id=str(project.id), root_path=normalized_root)
        if source != ProjectSource.AGENT:
            from app.tasks.index_tasks import spawn_initial_scan

            # Spawned tasks open a new session; commit so the row is visible.
            await self._projects.session.commit()
            spawn_initial_scan(project.id, normalized_root)
        return project

    async def create_project_from_device(
        self,
        *,
        user_id: UUID,
        device_id: UUID,
        name: str,
        host_root_path: str,
        remote_url: str | None = None,
    ):
        from app.core.enums import ProjectMode, ProjectSource
        from app.db.models.project import Project

        normalized_host = normalize_agent_host_path(host_root_path)
        if remote_url:
            team_project = await self._projects.find_team_github_project_for_member(
                user_id, remote_url
            )
            if team_project is not None:
                from app.core.access import require_project_access
                from app.repositories.project_device_link_repository import (
                    ProjectDeviceLinkRepository,
                )

                await require_project_access(
                    user_id,
                    team_project,
                    self._projects.session,
                    min_role="member",
                )
                await ProjectDeviceLinkRepository(self._projects.session).upsert(
                    project_id=team_project.id,
                    device_id=device_id,
                    user_id=user_id,
                )
                return team_project
        existing = await self._projects.get_by_host_path(user_id, normalized_host)
        if existing is not None:
            from app.core.exceptions import ConflictError

            raise ConflictError(f"Project already connected at {normalized_host}")

        project = Project(
            user_id=user_id,
            device_id=device_id,
            name=name.strip(),
            root_path=normalized_host,
            host_root_path=normalized_host,
            source=ProjectSource.AGENT.value,
            index_mode=ProjectMode.AGENT_ONLY.value,
            index_status="indexing_structural",
        )
        project = await self._projects.add(project)

        get_intelligence_repository().ensure_project(str(project.id))
        logger.info(
            "project.created_from_device",
            project_id=str(project.id),
            device_id=str(device_id),
            host_root_path=normalized_host,
        )
        return project

    async def get_for_user(self, user_id: UUID, project_id: UUID, *, min_role: str = "member"):
        from app.core.access import require_project_access
        from app.core.exceptions import NotFoundError

        project = await self._projects.get_by_id(project_id)
        if project is None:
            raise NotFoundError("Project", str(project_id))
        await require_project_access(
            user_id, project, self._projects.session, min_role=min_role
        )
        return project

    async def list_for_user(self, user_id: UUID):
        return await self._projects.list_for_user_or_member(user_id)

    async def trigger_reindex(self, user_id: UUID, project_id: UUID):
        from app.core.enums import ProjectSource

        project = await self.get_for_user(user_id, project_id, min_role="admin")
        project.index_status = "indexing_structural"
        project.index_error = None
        project.index_cancelled_at = None
        project.index_cancel_reason = None
        _touch_project(project)
        await self._projects.session.flush()
        if project.source != ProjectSource.GITHUB.value and project.source != ProjectSource.AGENT.value:
            from app.tasks.index_tasks import spawn_initial_scan

            await self._projects.session.commit()
            spawn_initial_scan(project.id, project.root_path)
        return project

    async def reindex_for_user(
        self,
        user_id: UUID,
        project_id: UUID,
        *,
        device_service,
        background_tasks=None,
    ) -> ProjectResponse:
        from fastapi import BackgroundTasks

        from app.core.enums import ProjectSource
        from app.tasks.github_tasks import schedule_github_index, spawn_github_index
        from app.tasks.index_tasks import schedule_initial_scan, spawn_initial_scan

        project = await self.get_for_user(user_id, project_id, min_role="admin")
        project.index_status = "indexing_structural"
        project.index_error = None
        project.index_cancelled_at = None
        project.index_cancel_reason = None
        _touch_project(project)
        await self._projects.session.flush()
        # Background / spawned index work must see committed status updates.
        await self._projects.session.commit()

        if project.source == ProjectSource.GITHUB.value and project.github_repo_full_name:
            if isinstance(background_tasks, BackgroundTasks):
                background_tasks.add_task(
                    schedule_github_index,
                    project.id,
                    user_id,
                    project.github_repo_full_name,
                    project.github_default_branch or "main",
                    force=True,
                )
            else:
                spawn_github_index(
                    project.id,
                    user_id,
                    project.github_repo_full_name,
                    project.github_default_branch or "main",
                    force=True,
                )
        if project.source == ProjectSource.AGENT.value and project.device_id:
            await device_service.queue_index_command(
                device_id=project.device_id,
                project_id=project.id,
                root_path=normalize_agent_host_path(project.host_root_path or project.root_path),
            )
        elif project.source == ProjectSource.GITHUB.value and project.device_id:
            await device_service.queue_index_command(
                device_id=project.device_id,
                project_id=project.id,
                root_path=normalize_agent_host_path(project.host_root_path or project.root_path),
            )
        elif project.source != ProjectSource.GITHUB.value and project.source != ProjectSource.AGENT.value:
            if isinstance(background_tasks, BackgroundTasks):
                background_tasks.add_task(
                    schedule_initial_scan,
                    project.id,
                    project.root_path,
                    force=True,
                )
            else:
                spawn_initial_scan(project.id, project.root_path, force=True)

        return await self._project_response(project)

    async def reenrich_context_for_user(
        self,
        user_id: UUID,
        project_id: UUID,
        *,
        force: bool = False,
    ) -> ProjectResponse:
        from app.index.enrichment_queue import schedule_contextual_reenrichment

        project = await self.get_for_user(user_id, project_id, min_role="admin")
        reset_count = await schedule_contextual_reenrichment(
            project.id,
            int(project.index_generation or 1),
            force=force,
        )
        if reset_count <= 0:
            # Still refresh response — scheduling may have started for empty repos.
            await self._projects.session.refresh(project)
        else:
            await self._projects.session.refresh(project)
        return await self._project_response(project)

    async def cancel_indexing(
        self,
        *,
        user_id: UUID,
        project_id: UUID,
        device_service,
    ) -> ProjectResponse:
        project = await self.get_for_user(user_id, project_id, min_role="admin")
        project.index_status = IndexStatus.CANCELLED.value
        project.index_cancelled_at = datetime.now(UTC)
        project.index_cancel_reason = "Cancelled by user"
        project.index_error = project.index_cancel_reason
        project.enrichment_stage = "cancelled"
        _touch_project(project)
        await self._projects.session.flush()

        from app.core.enums import IndexJobType
        from app.repositories.index_job_repository import IndexJobRepository

        jobs = IndexJobRepository(self._projects.session)
        await jobs.cancel_queued(project_id, IndexJobType.GITHUB_INDEX)
        await jobs.cancel_queued(project_id, IndexJobType.LOCAL_SCAN)

        if project.device_id:
            await device_service.queue_cancel_index_command(
                device_id=project.device_id,
                project_id=project.id,
            )

        return await self._project_response(project)

    async def apply_agent_batch(
        self,
        *,
        user_id: UUID,
        project_id: UUID,
        batch: dict,
    ) -> tuple:
        project = await self.get_for_user(user_id, project_id)
        return await self.apply_agent_batch_internal(project, batch=batch)

    async def apply_agent_batch_internal(self, project, *, batch: dict) -> tuple:
        import asyncio
        from app.core.enums import ProjectMode

        project_id = project.id
        if project.index_status == IndexStatus.CANCELLED.value:
            return project, project.file_count, project.symbol_count
        ingest = IngestService(get_intelligence_repository())
        repo = get_intelligence_repository()

        upserts = batch.get("upserts") or {}
        deletes = batch.get("deletes") or {}

        files = list(upserts.get("files") or [])
        file_contents = list(upserts.get("file_contents") or [])
        symbols = list(upserts.get("symbols") or [])
        edges = list(upserts.get("edges") or [])
        deleted_paths = list(deletes.get("paths") or [])
        payload: dict = {}
        used_server_root_scan = False

        extra_deleted_symbol_ids: list[str] = []

        if file_contents:
            payload = await asyncio.to_thread(
                ScanService().build_payload_from_contents,
                project_id=project_id,
                entries=file_contents,
                provenance="local",
            )
            files = payload["files"]
            symbols = payload["symbols"]
            edges = payload["edges"]
            for path in {entry["path"] for entry in file_contents}:
                extra_deleted_symbol_ids.extend(repo.list_symbol_ids_for_paths(str(project_id), [path]))
        elif files:
            from pathlib import Path

            root = Path(project.root_path)
            if root.is_dir():
                used_server_root_scan = True
                payload = await asyncio.to_thread(
                    ScanService().build_index_payload,
                    project_id=project.id,
                    root_path=str(root),
                    parsed_files=[f["path"] for f in files],
                    provenance="local",
                )
                symbols = payload["symbols"]
                edges = payload["edges"]
                files = payload["files"]
            else:
                payload = await asyncio.to_thread(
                    ScanService().build_payload_from_contents,
                    project_id=project_id,
                    entries=[
                        {
                            "path": f["path"],
                            "content_hash": f["content_hash"],
                            "language": f.get("language"),
                            "content": f.get("content", ""),
                        }
                        for f in files
                        if f.get("content")
                    ],
                    provenance="local",
                )
                if payload["files"]:
                    symbols = payload["symbols"]
                    edges = payload["edges"]
                    files = payload["files"]

        if (
            deleted_paths
            and (project.index_mode == ProjectMode.HYBRID.value or project.github_repo_full_name)
        ):
            from pathlib import Path

            remote_hashes = repo.list_remote_hashes(str(project_id))
            restore_paths = [path for path in deleted_paths if remote_hashes.get(path)]
            if restore_paths:
                remote_root = Path(project.root_path)
                if not remote_root.is_dir():
                    raise RuntimeError(
                        "Cannot restore GitHub baseline after local deletion: clone is unavailable"
                    )
                for path in restore_paths:
                    extra_deleted_symbol_ids.extend(
                        repo.list_symbol_ids_for_paths(str(project_id), [path])
                    )
                repo.clear_local_overrides(str(project_id), restore_paths)
                remote_payload = await asyncio.to_thread(
                    ScanService().build_index_payload,
                    project_id=project_id,
                    root_path=str(remote_root),
                    parsed_files=restore_paths,
                    provenance="remote",
                )
                files.extend(remote_payload["files"])
                symbols.extend(remote_payload["symbols"])
                edges.extend(remote_payload["edges"])
                restore_set = set(restore_paths)
                deleted_paths = [path for path in deleted_paths if path not in restore_set]

        deleted_symbol_ids = list(deletes.get("symbol_ids") or []) + extra_deleted_symbol_ids

        file_count, symbol_count = await asyncio.to_thread(
            ingest.apply_structural_batch,
            project_id=project_id,
            batch_seq=int(batch["batch_seq"]),
            merkle_root=batch.get("merkle_root"),
            index_generation=int(batch["index_generation"]),
            status=str(batch["status"]),
            deleted_paths=deleted_paths,
            deleted_symbol_ids=deleted_symbol_ids,
            renames=[r if isinstance(r, dict) else r.model_dump() for r in batch.get("renames", [])],
            files=files,
            symbols=symbols,
            edges=edges,
            source_stream="agent",
            file_sources=payload.get("file_sources"),
        )
        await ingest.delete_vectors_for_paths(
            project_id=project_id,
            deleted_paths=deleted_paths,
            deleted_symbol_ids=deleted_symbol_ids,
        )

        from app.intelligence.agent_mirror import (
            should_mirror_agent_batch,
            sync_agent_mirror_batch,
        )

        if should_mirror_agent_batch(project, used_server_root_scan=used_server_root_scan):
            mirror_sources = dict(payload.get("file_sources") or {})
            if mirror_sources or deleted_paths:
                await asyncio.to_thread(
                    sync_agent_mirror_batch,
                    user_id=str(project.user_id),
                    project_id=str(project_id),
                    file_sources=mirror_sources,
                    deleted_paths=deleted_paths,
                    display_name=project.name,
                )

        reconcile = IndexReconcileService(repo)
        local_ahead = reconcile.reconcile(project_id)
        if project.index_mode == ProjectMode.HYBRID.value or project.github_repo_full_name:
            project.local_ahead_count = local_ahead

        project.merkle_root = batch.get("merkle_root")
        batch_generation = int(batch["index_generation"])
        if batch_generation >= project.index_generation:
            project.index_generation = batch_generation
        project.file_count = file_count
        project.symbol_count = symbol_count
        status = str(batch["status"])
        if status == IndexStatus.READY_SEMANTIC.value:
            project.index_status = IndexStatus.INDEXING_SEMANTIC.value
        else:
            project.index_status = IndexStatus.INDEXING_STRUCTURAL.value
        project.index_error = None
        project.last_synced_at = datetime.now(UTC)
        _touch_project(project)
        await self._projects.session.flush()
        await self.update_stack_from_index(project, [f["path"] for f in files])
        # Enrichment is scheduled by the structural worker after the queue drains
        # (avoids racing /index/complete against in-flight structural batches).
        return project, file_count, symbol_count

    async def mark_agent_batch_queued(
        self,
        *,
        user_id: UUID,
        project_id: UUID,
        index_generation: int,
        merkle_root: str | None,
    ):
        project = await self.get_for_user(user_id, project_id)
        if project.index_status == IndexStatus.CANCELLED.value:
            return project
        if index_generation >= project.index_generation:
            project.index_generation = index_generation
        if merkle_root:
            project.merkle_root = merkle_root
        project.index_status = IndexStatus.INDEXING_STRUCTURAL.value
        project.index_error = None
        project.last_synced_at = datetime.now(UTC)
        _touch_project(project)
        await self._projects.session.flush()
        return project

    async def report_agent_index_failure(
        self,
        *,
        user_id: UUID,
        project_id: UUID,
        error: str,
    ):
        project = await self.get_for_user(user_id, project_id)
        if project.index_status == IndexStatus.CANCELLED.value:
            return project
        project.index_status = IndexStatus.FAILED.value
        project.index_error = error.strip()[:4096] or "Indexing failed on agent"
        _touch_project(project)
        await self._projects.session.flush()
        logger.warning(
            "project.agent_index_failed",
            project_id=str(project_id),
            error=project.index_error,
        )
        return project

    async def delete_project(self, user_id: UUID, project_id: UUID) -> None:
        project = await self.get_for_user(user_id, project_id, min_role="admin")
        if not getattr(project, "is_overlay", False):
            overlays = await self._overlays().list_for_parent(project.id)
            for ov in overlays:
                await self._purge_index(ov.overlay_project_id, user_id=ov.user_id)
                overlay_row = await self._projects.get_by_id(ov.overlay_project_id)
                if overlay_row is not None:
                    await self._projects.delete(overlay_row)

        await self._purge_index(project.id, user_id=project.user_id)
        await self._projects.delete(project)
        logger.info("project.deleted", project_id=str(project.id), user_id=str(user_id))

    async def _purge_index(self, project_id, *, user_id) -> None:
        from app.infrastructure.qdrant_client import get_vector_store

        pid = str(project_id)
        repo = get_intelligence_repository()
        repo.delete_project_data(pid)
        repo.hard_delete_tombstones(pid, older_than_days=0)

        vector_store = get_vector_store()
        if vector_store is not None:
            vector_store.delete_project(project_id)

        import asyncio
        from app.intelligence.agent_mirror import delete_agent_mirror

        await asyncio.to_thread(delete_agent_mirror, str(user_id), pid)

    async def update_stack_from_index(self, project, file_paths: list[str]) -> None:
        from app.intelligence.stack import detect_stack_from_paths

        project.stack_json = detect_stack_from_paths(file_paths)
        await self._projects.session.flush()

    def get_remote_hashes(self, project_id: UUID) -> dict[str, str]:
        return get_intelligence_repository().list_remote_hashes(str(project_id))

    async def try_auto_link_device(
        self,
        *,
        user_id: UUID,
        device_id: UUID,
        repos: list[dict] | None,
        host_root_path: str | None = None,
    ) -> UUID | None:
        from app.core.enums import ProjectMode

        if not repos:
            return None
        for repo in repos:
            remote = repo.get("remote_url") or ""
            project = await self._projects.find_github_project_for_remote(user_id, remote)
            if project is None:
                project = await self._projects.find_team_github_project_for_member(
                    user_id, remote
                )
                if project is not None:
                    from app.core.access import get_membership_role
                    from app.core.roles import role_gte
                    from app.repositories.project_device_link_repository import (
                        ProjectDeviceLinkRepository,
                    )

                    if project.organization_id:
                        role = await get_membership_role(
                            user_id,
                            project.organization_id,
                            self._projects.session,
                        )
                        if not role or not role_gte(role, "member"):
                            continue
                    _, triggered = await ProjectDeviceLinkRepository(
                        self._projects.session
                    ).upsert(
                        project_id=project.id,
                        device_id=device_id,
                        user_id=user_id,
                    )
                    if triggered:
                        return project.id
                    continue
            if project is None:
                continue
            repo_path = repo.get("path") or host_root_path
            newly_linked = False
            if project.device_id is None and repo_path:
                project.device_id = device_id
                project.host_root_path = normalize_agent_host_path(repo_path)
                newly_linked = True
            elif (
                project.device_id == device_id
                and project.host_root_path is None
                and repo_path
            ):
                project.host_root_path = normalize_agent_host_path(repo_path)
                newly_linked = True
            if project.index_mode != ProjectMode.HYBRID.value:
                project.index_mode = ProjectMode.HYBRID.value
                newly_linked = True
            if not newly_linked:
                continue
            await self._projects.session.flush()
            logger.info(
                "project.auto_linked",
                project_id=str(project.id),
                device_id=str(device_id),
                repo=project.github_repo_full_name,
            )
            return project.id
        return None

    def _overlays(self):
        from app.repositories.project_overlays_repository import ProjectOverlaysRepository

        return ProjectOverlaysRepository(self._projects.session)

    async def ensure_overlay(self, user_id: UUID, parent_project_id: UUID):
        parent = await self.get_for_user(user_id, parent_project_id)
        return await self._overlays().find_or_create(
            user_id=user_id,
            parent_project_id=parent.id,
            org_id=parent.organization_id,
            parent_name=parent.name,
            parent_root=parent.root_path or parent.host_root_path or "overlay",
        )

    async def get_overlay(self, user_id: UUID, parent_project_id: UUID):
        await self.get_for_user(user_id, parent_project_id)
        return await self._overlays().get_for_user(user_id, parent_project_id)

    async def active_overlay_id(self, user_id: UUID, parent_project_id: UUID):
        overlay = await self._overlays().get_for_user(user_id, parent_project_id)
        if overlay is not None and overlay.status not in ("idle", "failed"):
            return overlay.overlay_project_id
        return None

    async def resolve_agent_index_project_id(self, user_id: UUID, project_id: UUID) -> UUID:
        project = await self.get_for_user(user_id, project_id)
        if getattr(project, "is_overlay", False) or project.user_id == user_id:
            return project.id
        overlay = await self.ensure_overlay(user_id, project.id)
        await self._overlays().update_status(overlay.id, status="indexing")
        return overlay.overlay_project_id

    async def mark_overlay_row_status(self, overlay_project_id: UUID, *, status: str) -> None:
        ov = await self._overlays().get_by_overlay_project(overlay_project_id)
        if ov is None:
            return
        await self._overlays().update_status(ov.id, status=status)

    async def remote_hashes_for_agent(self, user_id: UUID, project_id: UUID) -> dict[str, str]:
        project = await self.get_for_user(user_id, project_id)
        target_id = project.id
        if getattr(project, "is_overlay", False):
            ov = await self._overlays().get_by_overlay_project(project.id)
            if ov is not None:
                target_id = ov.parent_project_id
        return self.get_remote_hashes(target_id)
