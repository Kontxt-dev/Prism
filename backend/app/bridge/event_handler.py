"""F20 — Bridge event handler.

Processes events sent by the local Bridge CLI and takes appropriate action:
  - workspace_opened  → auto-register or update project; trigger fast scan; update active_project_id
  - file_changed      → incremental re-index affected file
  - git_commit        → record event + trigger fast scan
  - file_opened       → record event (analytics)
  - selection_shared  → store selection for next task creation
  - prompt_feedback   → pass to preference learning pipeline
"""
from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import BridgeEventType, ConnectionStatus, IndexStatus, ProjectSource
from app.core.logging import get_logger
from app.repositories.connection_repository import ConnectionRepository
from app.repositories.project_repository import ProjectEventRepository, ProjectFileRepository, ProjectRepository
from app.schemas.bridge import BridgeEventRequest
from app.services.path_mapper import path_mapper

logger = get_logger(__name__)


class BridgeEventHandler:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._projects = ProjectRepository(session)
        self._files = ProjectFileRepository(session)
        self._events = ProjectEventRepository(session)
        self._connections = ConnectionRepository(session)

    async def handle(self, event: BridgeEventRequest) -> UUID | None:
        """Dispatch event to the right handler; return project_id if found/created."""
        connection = await self._connections.get_by_device_token(event.device_token)
        if connection is None:
            raise ValueError("Unknown device_token")

        now = datetime.now(UTC)
        connection.last_seen_at = now
        if connection.status == ConnectionStatus.PENDING:
            connection.status = ConnectionStatus.CONNECTED
            connection.connected_at = connection.connected_at or now
        await self._session.flush()

        project_id: UUID | None = None

        if event.event_type == BridgeEventType.WORKSPACE_OPENED:
            project_id = await self._on_workspace_opened(connection, event)
        elif event.event_type == BridgeEventType.FILE_CHANGED:
            project_id = await self._on_file_changed(connection.user_id, event)
        elif event.event_type == BridgeEventType.GIT_COMMIT:
            project_id = await self._on_git_commit(connection.user_id, event)
        elif event.event_type in (BridgeEventType.FILE_OPENED, BridgeEventType.SELECTION_SHARED):
            project_id = await self._on_generic(connection.user_id, event)
        elif event.event_type == BridgeEventType.PROMPT_FEEDBACK:
            project_id = await self._on_prompt_feedback(connection.user_id, event)

        # Update active_project_id on the connection for quick lookup
        if project_id is not None and connection.active_project_id != project_id:
            connection.active_project_id = project_id
            await self._session.flush()

        return project_id

    # ── Handlers ─────────────────────────────────────────────────────────────

    async def _on_workspace_opened(self, connection, event: BridgeEventRequest) -> UUID | None:
        user_id = connection.user_id
        if not event.project_root:
            return None

        # Bridge sends host paths; map to container path for the indexer
        host_root = event.project_root
        container_root = path_mapper.to_container(host_root)

        project_name = event.payload.get("name") or _basename(host_root) or "Untitled"

        # Try by container path first, then host path (handles first-time setup)
        existing = await self._projects.get_by_path_for_user(user_id, container_root)
        if existing is None and host_root != container_root:
            existing = await self._projects.get_by_path_for_user(user_id, host_root)

        if existing is None:
            project = await self._projects.create(
                user_id=user_id,
                name=project_name,
                root_path=container_root,
                source=ProjectSource.BRIDGE,
            )
            project.host_root_path = host_root
            await self._session.flush()
            logger.info(
                "bridge.project_auto_created",
                user_id=str(user_id),
                project_id=str(project.id),
                host_root=host_root,
                container_root=container_root,
            )
            # Fire fast scan asynchronously (local or remote via Bridge)
            asyncio.create_task(self._trigger_fast_scan(project.id, container_root, host_root))
        else:
            project = existing
            # Keep host_root_path and container path up to date
            if project.host_root_path != host_root:
                project.host_root_path = host_root
            if project.root_path != container_root:
                project.root_path = container_root
            await self._session.flush()

            # Reconcile: if deep scan not done, re-trigger fast scan
            source = event.payload.get("source", "")
            needs_reconcile = source == "daemon_restart" or project.index_status in (
                IndexStatus.PENDING, IndexStatus.FAILED
            )
            if needs_reconcile:
                asyncio.create_task(self._trigger_fast_scan(project.id, container_root, host_root))

        await self._events.create(
            project_id=project.id,
            event_type=event.event_type,
            payload={**event.payload, "host_root": host_root, "container_root": container_root},
        )
        return project.id

    async def _on_file_changed(self, user_id: UUID, event: BridgeEventRequest) -> UUID | None:
        if not event.project_root:
            return None

        host_root = event.project_root
        container_root = path_mapper.to_container(host_root)

        project = await self._projects.get_by_path_for_user(user_id, container_root)
        if project is None and host_root != container_root:
            project = await self._projects.get_by_path_for_user(user_id, host_root)
        if project is None:
            return None

        changed_path: str | None = event.payload.get("path")
        remote_index = path_mapper.needs_remote_index(host_root, container_root)

        if changed_path and not remote_index:
            import hashlib
            import pathlib

            from app.indexer.scanner import _EXT_LANG

            # Normalize: hook may send absolute path — convert to relative
            if changed_path.startswith(host_root):
                changed_path = changed_path[len(host_root.rstrip("/\\")) + 1:]
            elif changed_path.startswith(container_root):
                changed_path = changed_path[len(container_root.rstrip("/")) + 1:]
            changed_path = changed_path.replace("\\", "/").lstrip("/")

            full_path = pathlib.Path(container_root) / changed_path
            try:
                ext = full_path.suffix.lower()
                language = _EXT_LANG.get(ext)
                content = full_path.read_bytes()
                content_hash = hashlib.sha256(content).hexdigest()

                # Check if content actually changed before re-indexing
                existing_file = await self._files.get_by_project_and_path(project.id, changed_path)
                if existing_file and existing_file.content_hash == content_hash:
                    # No change — still record the event but skip re-index
                    await self._events.create(
                        project_id=project.id,
                        event_type=event.event_type,
                        payload=event.payload,
                    )
                    return project.id

                text = content.decode("utf-8", errors="ignore")

                from app.indexer.symbol_extractor import extract_symbols
                symbols = extract_symbols(changed_path, language, text)

                await self._files.upsert(
                    project_id=project.id,
                    path=changed_path,
                    language=language,
                    content_hash=content_hash,
                    summary=symbols.summary,
                    symbol_count=len(symbols.symbols),
                    symbols_json={"symbols": [s.__dict__ for s in symbols.symbols]} if symbols.symbols else None,
                )
                project.last_synced_at = datetime.now(UTC)

                # Enqueue deep indexing for this single file
                asyncio.create_task(self._trigger_file_deep_index(project.id, changed_path, content, language))

            except (OSError, PermissionError) as e:
                logger.warning(
                    "bridge.file_changed.read_error",
                    path=str(full_path),
                    error=str(e),
                )
        elif changed_path and remote_index:
            logger.debug(
                "bridge.file_changed.remote_deferred",
                project_id=str(project.id),
                path=changed_path,
            )

        await self._events.create(
            project_id=project.id,
            event_type=event.event_type,
            payload=event.payload,
        )
        return project.id

    async def _on_git_commit(self, user_id: UUID, event: BridgeEventRequest) -> UUID | None:
        if not event.project_root:
            return None

        host_root = event.project_root
        container_root = path_mapper.to_container(host_root)
        project = await self._projects.get_by_path_for_user(user_id, container_root)
        if project is None and host_root != container_root:
            project = await self._projects.get_by_path_for_user(user_id, host_root)
        if project is None:
            return None

        await self._events.create(
            project_id=project.id,
            event_type=event.event_type,
            payload=event.payload,
        )

        asyncio.create_task(self._trigger_fast_scan(project.id, project.root_path, host_root))
        return project.id

    async def _on_generic(self, user_id: UUID, event: BridgeEventRequest) -> UUID | None:
        if not event.project_root:
            return None
        container_root = path_mapper.to_container(event.project_root)
        project = await self._projects.get_by_path_for_user(user_id, container_root)
        if project is None:
            project = await self._projects.get_by_path_for_user(user_id, event.project_root)
        if project is None:
            return None
        await self._events.create(
            project_id=project.id,
            event_type=event.event_type,
            payload=event.payload,
        )
        return project.id

    async def _on_prompt_feedback(self, user_id: UUID, event: BridgeEventRequest) -> UUID | None:
        logger.info(
            "bridge.prompt_feedback",
            user_id=str(user_id),
            payload=event.payload,
        )
        return None

    # ── Internal helpers ──────────────────────────────────────────────────────

    async def _trigger_fast_scan(self, project_id: UUID, root_path: str, host_root: str | None = None) -> None:
        try:
            from app.indexer.service import get_indexer
            indexer = get_indexer()
            await indexer.enqueue_fast_scan(project_id, root_path, host_root=host_root or root_path)
        except Exception as e:
            logger.error("bridge.trigger_fast_scan.error", project_id=str(project_id), error=str(e))

    async def _trigger_file_deep_index(
        self, project_id: UUID, rel_path: str, content: bytes, language: str | None
    ) -> None:
        try:
            from app.indexer.service import get_indexer
            indexer = get_indexer()
            await indexer.enqueue_file_deep_index(project_id, rel_path, content, language)
        except Exception as e:
            logger.warning(
                "bridge.trigger_file_deep_index.error",
                project_id=str(project_id),
                path=rel_path,
                error=str(e),
            )


def _basename(path: str) -> str:
    if not path:
        return ""
    normalized = path.replace("\\", "/").rstrip("/")
    return normalized.rsplit("/", 1)[-1] if normalized else ""
