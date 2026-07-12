from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from app.core.logging import get_logger
from app.intelligence.dependencies import get_intelligence_repository
from app.intelligence.reconcile import IndexReconcileService
from app.intelligence.services import IngestService, ScanService
from app.repositories.project_repository import ProjectRepository

logger = get_logger(__name__)


class ProjectService:
    def __init__(self, project_repository: ProjectRepository) -> None:
        self._projects = project_repository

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
            from app.tasks.index_tasks import schedule_initial_scan

            schedule_initial_scan(project.id, normalized_root)
        return project

    async def create_project_from_device(
        self,
        *,
        user_id: UUID,
        device_id: UUID,
        name: str,
        host_root_path: str,
    ):
        from pathlib import Path

        from app.core.enums import ProjectMode, ProjectSource
        from app.db.models.project import Project

        normalized_host = str(Path(host_root_path).resolve())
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

    async def get_for_user(self, user_id: UUID, project_id: UUID):
        project = await self._projects.get_by_id_for_user(project_id, user_id)
        if project is None:
            from app.core.exceptions import NotFoundError

            raise NotFoundError("Project", str(project_id))
        return project

    async def list_for_user(self, user_id: UUID):
        return await self._projects.list_for_user(user_id)

    async def trigger_reindex(self, user_id: UUID, project_id: UUID):
        from app.core.enums import ProjectSource

        project = await self.get_for_user(user_id, project_id)
        project.index_status = "indexing_structural"
        project.index_error = None
        await self._projects.session.flush()
        if project.source != ProjectSource.GITHUB.value and project.source != ProjectSource.AGENT.value:
            from app.tasks.index_tasks import schedule_initial_scan

            schedule_initial_scan(project.id, project.root_path)
        return project

    async def apply_agent_batch(
        self,
        *,
        user_id: UUID,
        project_id: UUID,
        batch: dict,
    ) -> tuple:
        from app.core.enums import ProjectMode

        project = await self.get_for_user(user_id, project_id)
        ingest = IngestService(get_intelligence_repository())
        repo = get_intelligence_repository()

        upserts = batch.get("upserts") or {}
        deletes = batch.get("deletes") or {}

        files = list(upserts.get("files") or [])
        file_contents = list(upserts.get("file_contents") or [])
        symbols = list(upserts.get("symbols") or [])
        edges = list(upserts.get("edges") or [])

        extra_deleted_symbol_ids: list[str] = []

        if file_contents:
            payload = ScanService().build_payload_from_contents(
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
                payload = ScanService().build_index_payload(
                    project_id=project.id,
                    root_path=str(root),
                    parsed_files=[f["path"] for f in files],
                    provenance="local",
                )
                symbols = payload["symbols"]
                edges = payload["edges"]
                files = payload["files"]
            else:
                payload = ScanService().build_payload_from_contents(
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

        deleted_symbol_ids = list(deletes.get("symbol_ids") or []) + extra_deleted_symbol_ids

        file_count, symbol_count = await ingest.apply_batch(
            project_id=project_id,
            batch_seq=int(batch["batch_seq"]),
            merkle_root=batch.get("merkle_root"),
            index_generation=int(batch["index_generation"]),
            status=str(batch["status"]),
            deleted_paths=list(deletes.get("paths") or []),
            deleted_symbol_ids=deleted_symbol_ids,
            renames=[r if isinstance(r, dict) else r.model_dump() for r in batch.get("renames", [])],
            files=files,
            symbols=symbols,
            edges=edges,
            vectors=[v if isinstance(v, dict) else v.model_dump() for v in batch.get("vectors", [])],
        )

        reconcile = IndexReconcileService(repo)
        local_ahead = reconcile.reconcile(project_id)
        if project.index_mode == ProjectMode.HYBRID.value or project.github_repo_full_name:
            project.local_ahead_count = local_ahead

        project.merkle_root = batch.get("merkle_root")
        project.index_generation = int(batch["index_generation"])
        project.file_count = file_count
        project.symbol_count = symbol_count
        project.index_status = str(batch["status"])
        project.index_error = None
        project.last_synced_at = datetime.now(UTC)
        await self._projects.session.flush()
        await self.update_stack_from_index(project, [f["path"] for f in files])
        return project, file_count, symbol_count

    async def delete_project(self, user_id: UUID, project_id: UUID) -> None:
        from app.infrastructure.qdrant_client import get_vector_store

        project = await self.get_for_user(user_id, project_id)
        pid = str(project.id)

        repo = get_intelligence_repository()
        repo.delete_project_data(pid)
        repo.hard_delete_tombstones(pid, older_than_days=0)

        vector_store = get_vector_store()
        if vector_store is not None:
            vector_store.delete_project(project.id)

        await self._projects.delete(project)
        logger.info("project.deleted", project_id=pid, user_id=str(user_id))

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
        from pathlib import Path

        from app.core.enums import ProjectMode

        if not repos:
            return None
        for repo in repos:
            remote = repo.get("remote_url") or ""
            project = await self._projects.find_github_project_for_remote(user_id, remote)
            if project is None:
                continue
            repo_path = repo.get("path") or host_root_path
            if project.device_id is None and repo_path:
                project.device_id = device_id
                project.host_root_path = str(Path(repo_path).resolve())
            if project.index_mode != ProjectMode.HYBRID.value:
                project.index_mode = ProjectMode.HYBRID.value
            await self._projects.session.flush()
            logger.info(
                "project.auto_linked",
                project_id=str(project.id),
                device_id=str(device_id),
                repo=project.github_repo_full_name,
            )
            return project.id
        return None
