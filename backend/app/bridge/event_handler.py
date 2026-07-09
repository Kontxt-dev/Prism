"""F20 — Bridge event handler.

Processes events sent by the local Bridge CLI and takes appropriate action:
  - workspace_opened  → auto-register or update project; trigger structural scan
  - file_changed      → structural re-index + hot_cache.record_file_edited
  - file_opened       → hot_cache.record_file_opened (recency boost)
  - selection_shared  → hot_cache.record_selection (highest-priority anchor)
  - git_commit        → record event + trigger full structural scan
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
        elif event.event_type == BridgeEventType.FILE_OPENED:
            project_id = await self._on_file_opened(connection.user_id, event)
        elif event.event_type == BridgeEventType.SELECTION_SHARED:
            project_id = await self._on_selection_shared(connection.user_id, event)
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
            if project.host_root_path != host_root:
                project.host_root_path = host_root
            if project.root_path != container_root:
                project.root_path = container_root
            await self._session.flush()

            # Reconcile pending/failed index only
            if project.index_status in (IndexStatus.PENDING, IndexStatus.FAILED):
                asyncio.create_task(self._trigger_fast_scan(project.id, container_root, host_root))

        _touch_workspace_meta(project, event.payload, event.event_type.value)

        await self._events.create(
            project_id=project.id,
            event_type=event.event_type,
            payload={**event.payload, "host_root": host_root, "container_root": container_root},
        )
        logger.info(
            "bridge.workspace_opened",
            project_id=str(project.id),
            host_root=host_root,
            source=event.payload.get("source"),
            hook=event.payload.get("hook"),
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

        if changed_path:
            changed_path = path_mapper.to_relative(host_root, changed_path)
            if container_root != host_root:
                changed_path = path_mapper.to_relative(container_root, changed_path) or changed_path
            changed_path = changed_path.replace("\\", "/").lstrip("/")

        if changed_path and not remote_index:
            import hashlib
            import pathlib

            from app.indexer.scanner import _EXT_LANG
            from app.indexer.service import get_indexer

            change_type = event.payload.get("change_type", "modified")
            indexer = get_indexer()

            if change_type == "deleted":
                await indexer.remove_indexed_paths(project.id, [changed_path])
                project.last_synced_at = datetime.now(UTC)
            else:
                full_path = pathlib.Path(container_root) / changed_path
                try:
                    ext = full_path.suffix.lower()
                    language = _EXT_LANG.get(ext)
                    content = full_path.read_bytes()
                    content_hash = hashlib.sha256(content).hexdigest()

                    existing_file = await self._files.get_by_project_and_path(project.id, changed_path)
                    if existing_file and existing_file.content_hash == content_hash:
                        await self._events.create(
                            project_id=project.id,
                            event_type=event.event_type,
                            payload=event.payload,
                        )
                        return project.id

                    await indexer.index_changed_file(
                        project.id, changed_path, content, language, content_hash
                    )
                    project.last_synced_at = datetime.now(UTC)
                    # Update hot cache — boost this file in synthesis retrieval
                    asyncio.create_task(
                        _record_file_edited_bg(project.id, changed_path)
                    )
                except (OSError, PermissionError) as e:
                    logger.warning(
                        "bridge.file_changed.read_error",
                        path=str(full_path),
                        error=str(e),
                    )
        elif changed_path and remote_index:
            asyncio.create_task(_record_file_edited_bg(project.id, changed_path))
            logger.debug(
                "bridge.file_changed.remote_hot_cache",
                project_id=str(project.id),
                path=changed_path,
            )

        await self._events.create(
            project_id=project.id,
            event_type=event.event_type,
            payload=event.payload,
        )
        _touch_workspace_meta(project, event.payload, event.event_type.value)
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

    async def _on_file_opened(self, user_id: UUID, event: BridgeEventRequest) -> UUID | None:
        if not event.project_root:
            return None
        container_root = path_mapper.to_container(event.project_root)
        project = await self._projects.get_by_path_for_user(user_id, container_root)
        if project is None:
            project = await self._projects.get_by_path_for_user(user_id, event.project_root)
        if project is None:
            return None

        file_path = event.payload.get("path", "")
        if file_path:
            rel = path_mapper.to_relative(event.project_root, file_path)
            if project.root_path:
                rel = path_mapper.to_relative(project.root_path, rel) or rel
            rel = rel.replace("\\", "/").lstrip("/")
            if rel:
                asyncio.create_task(_record_file_opened_bg(project.id, rel))

        await self._events.create(
            project_id=project.id,
            event_type=event.event_type,
            payload=event.payload,
        )
        _touch_workspace_meta(project, event.payload, event.event_type.value)
        logger.info(
            "bridge.file_opened",
            project_id=str(project.id),
            path=event.payload.get("path"),
            source=event.payload.get("source"),
            hook=event.payload.get("hook"),
        )
        return project.id
        if not event.project_root:
            return None
        container_root = path_mapper.to_container(event.project_root)
        project = await self._projects.get_by_path_for_user(user_id, container_root)
        if project is None:
            project = await self._projects.get_by_path_for_user(user_id, event.project_root)
        if project is None:
            return None

        payload = event.payload
        sel_path = payload.get("path", "")
        if sel_path:
            rel = path_mapper.to_relative(event.project_root, sel_path)
            if project.root_path:
                rel = path_mapper.to_relative(project.root_path, rel) or rel
            rel = rel.replace("\\", "/").lstrip("/")
            asyncio.create_task(
                _record_selection_bg(
                    project.id,
                    rel,
                    payload.get("line_start", 0),
                    payload.get("line_end", 0),
                    payload.get("snippet", ""),
                )
            )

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
            await indexer.enqueue_scan(project_id, root_path, host_root=host_root or root_path)
        except Exception as e:
            logger.error("bridge.trigger_fast_scan.error", project_id=str(project_id), error=str(e))


def _basename(path: str) -> str:
    if not path:
        return ""
    normalized = path.replace("\\", "/").rstrip("/")
    return normalized.rsplit("/", 1)[-1] if normalized else ""


def _touch_workspace_meta(project, payload: dict, event_type: str) -> None:
    """Track whether workspace activity came from live Cursor hooks vs manual sync."""
    stack = dict(project.stack_json or {})
    source = str(payload.get("source") or "")
    hook = payload.get("hook")
    if source == "cursor_live" or hook:
        stack["workspace_source"] = "cursor_live"
        stack["last_cursor_event_at"] = datetime.now(UTC).isoformat()
        stack["last_cursor_hook"] = hook or event_type
        if payload.get("path"):
            stack["last_cursor_file"] = payload["path"]
    elif source:
        stack["workspace_source"] = source
    project.stack_json = stack


def _workspace_is_live(stack: dict | None, *, within_minutes: int = 10) -> bool:
    if not stack or stack.get("workspace_source") != "cursor_live":
        return False
    raw = stack.get("last_cursor_event_at")
    if not raw:
        return False
    try:
        ts = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=UTC)
    except (TypeError, ValueError):
        return False
    return (datetime.now(UTC) - ts).total_seconds() < within_minutes * 60


# ── Hot-cache fire-and-forget coroutines ──────────────────────────────────────

async def _record_file_edited_bg(project_id, path: str) -> None:
    try:
        from app.sync.hot_cache import record_file_edited
        await record_file_edited(project_id, path)
    except Exception:
        pass


async def _record_file_opened_bg(project_id, path: str) -> None:
    try:
        from app.sync.hot_cache import record_file_opened
        await record_file_opened(project_id, path)
    except Exception:
        pass


async def _record_selection_bg(
    project_id,
    path: str,
    line_start: int,
    line_end: int,
    snippet: str,
) -> None:
    try:
        from app.sync.hot_cache import record_selection
        await record_selection(project_id, path, line_start, line_end, snippet)
    except Exception:
        pass
