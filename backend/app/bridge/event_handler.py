"""F20 — Bridge event handler.

Processes events sent by the local Bridge CLI and takes appropriate action:
  - workspace_opened  → auto-register or update project; trigger fast scan
  - file_changed      → incremental re-index affected file
  - git_commit        → record event + trigger re-index
  - file_opened       → record event (analytics)
  - selection_shared  → store selection for next task creation
  - prompt_feedback   → pass to preference learning pipeline
"""
from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import BridgeEventType, ConnectionStatus, IndexStatus, ProjectSource
from app.core.logging import get_logger
from app.repositories.connection_repository import ConnectionRepository
from app.repositories.project_repository import ProjectEventRepository, ProjectFileRepository, ProjectRepository
from app.schemas.bridge import BridgeEventRequest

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
        # Verify device token and update heartbeat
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
            project_id = await self._on_workspace_opened(connection.user_id, event)
        elif event.event_type == BridgeEventType.FILE_CHANGED:
            project_id = await self._on_file_changed(connection.user_id, event)
        elif event.event_type == BridgeEventType.GIT_COMMIT:
            project_id = await self._on_git_commit(connection.user_id, event)
        elif event.event_type in (BridgeEventType.FILE_OPENED, BridgeEventType.SELECTION_SHARED):
            project_id = await self._on_generic(connection.user_id, event)
        elif event.event_type == BridgeEventType.PROMPT_FEEDBACK:
            project_id = await self._on_prompt_feedback(connection.user_id, event)

        return project_id

    # ── Handlers ─────────────────────────────────────────────────────────────

    async def _on_workspace_opened(self, user_id: UUID, event: BridgeEventRequest) -> UUID | None:
        if not event.project_root:
            return None

        project_name = event.payload.get("name") or event.project_root.split("/")[-1] or "Untitled"
        existing = await self._projects.get_by_path_for_user(user_id, event.project_root)

        if existing is None:
            project = await self._projects.create(
                user_id=user_id,
                name=project_name,
                root_path=event.project_root,
                source=ProjectSource.BRIDGE,
            )
            logger.info(
                "bridge.project_auto_created",
                user_id=str(user_id),
                project_id=str(project.id),
                root_path=event.project_root,
            )
            # Fire-and-forget fast scan
            from app.indexer.service import get_indexer
            indexer = get_indexer()
            await indexer.enqueue_fast_scan(project.id, project.root_path)
        else:
            project = existing

        await self._events.create(
            project_id=project.id,
            event_type=event.event_type,
            payload=event.payload,
        )
        return project.id

    async def _on_file_changed(self, user_id: UUID, event: BridgeEventRequest) -> UUID | None:
        if not event.project_root:
            return None

        project = await self._projects.get_by_path_for_user(user_id, event.project_root)
        if project is None:
            return None

        changed_path: str | None = event.payload.get("path")
        if changed_path:
            from app.indexer.scanner import scan_directory, _EXT_LANG
            import pathlib, hashlib

            full_path = pathlib.Path(event.project_root) / changed_path
            try:
                ext = full_path.suffix.lower()
                language = _EXT_LANG.get(ext)
                content = full_path.read_bytes()
                content_hash = hashlib.sha256(content).hexdigest()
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
                )
                project.last_synced_at = datetime.now(UTC)
            except (OSError, PermissionError):
                pass

        await self._events.create(
            project_id=project.id,
            event_type=event.event_type,
            payload=event.payload,
        )
        return project.id

    async def _on_git_commit(self, user_id: UUID, event: BridgeEventRequest) -> UUID | None:
        if not event.project_root:
            return None

        project = await self._projects.get_by_path_for_user(user_id, event.project_root)
        if project is None:
            return None

        await self._events.create(
            project_id=project.id,
            event_type=event.event_type,
            payload=event.payload,
        )

        # After a commit, trigger a fast scan to pick up new/deleted files
        from app.indexer.service import get_indexer
        indexer = get_indexer()
        await indexer.enqueue_fast_scan(project.id, project.root_path)

        return project.id

    async def _on_generic(self, user_id: UUID, event: BridgeEventRequest) -> UUID | None:
        if not event.project_root:
            return None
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
        # Future: wire to preference learning pipeline
        logger.info(
            "bridge.prompt_feedback",
            user_id=str(user_id),
            payload=event.payload,
        )
        return None
