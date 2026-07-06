"""F18 — Codebase Indexer Service.

Manages fast scan (file inventory) and deep scan (symbol extraction)
as background asyncio tasks — no Celery required.
"""
from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import IndexStatus
from app.core.logging import get_logger
from app.db.models.project import Project
from app.indexer.scanner import ScannedFile, scan_directory
from app.indexer.symbol_extractor import extract_symbols
from app.repositories.project_repository import ProjectFileRepository, ProjectRepository

logger = get_logger(__name__)


class IndexerService:
    """Coordinate project scanning.  Uses asyncio tasks — fire-and-forget."""

    def __init__(self, session_factory) -> None:
        # session_factory: () -> AsyncContextManager[AsyncSession]
        self._session_factory = session_factory

    # ── Public API ───────────────────────────────────────────────────────────

    async def enqueue_fast_scan(self, project_id: UUID, root_path: str) -> None:
        """Start a fast scan in the background (don't await)."""
        asyncio.create_task(
            self._fast_scan(project_id, root_path),
            name=f"fast_scan:{project_id}",
        )

    async def enqueue_deep_scan(self, project_id: UUID, root_path: str) -> None:
        """Start a deep scan (symbol extraction) in the background."""
        asyncio.create_task(
            self._deep_scan(project_id, root_path),
            name=f"deep_scan:{project_id}",
        )

    # ── Fast scan ────────────────────────────────────────────────────────────

    async def _fast_scan(self, project_id: UUID, root_path: str) -> None:
        logger.info("indexer.fast_scan.started", project_id=str(project_id))
        try:
            await self._set_status(project_id, IndexStatus.INDEXING)

            # Run directory walk in a thread to avoid blocking the event loop
            files: list[ScannedFile] = await asyncio.to_thread(scan_directory, root_path)

            async with self._session_factory() as session:
                file_repo = ProjectFileRepository(session)
                proj_repo = ProjectRepository(session)

                for f in files:
                    await file_repo.upsert(
                        project_id=project_id,
                        path=f.path,
                        language=f.language,
                        content_hash=f.content_hash,
                    )

                project = await proj_repo.get_by_id(project_id)
                if project:
                    project.file_count = len(files)
                    project.index_status = IndexStatus.READY
                    project.last_synced_at = datetime.now(UTC)
                    project.index_error = None

                await session.commit()

            logger.info("indexer.fast_scan.done", project_id=str(project_id), file_count=len(files))

        except Exception as exc:
            logger.error("indexer.fast_scan.failed", project_id=str(project_id), error=str(exc))
            await self._set_status(project_id, IndexStatus.FAILED, error=str(exc))

    # ── Deep scan ────────────────────────────────────────────────────────────

    async def _deep_scan(self, project_id: UUID, root_path: str) -> None:
        """Re-read files and extract symbols.  Runs after fast scan."""
        logger.info("indexer.deep_scan.started", project_id=str(project_id))
        try:
            import pathlib

            async with self._session_factory() as session:
                file_repo = ProjectFileRepository(session)
                files = await file_repo.list_for_project(project_id, limit=5000)

                updated = 0
                for db_file in files:
                    abs_path = pathlib.Path(root_path) / db_file.path
                    try:
                        content = abs_path.read_text(encoding="utf-8", errors="ignore")
                    except (OSError, PermissionError):
                        continue

                    symbols = extract_symbols(db_file.path, db_file.language, content)
                    db_file.summary = symbols.summary
                    db_file.symbol_count = len(symbols.symbols)
                    updated += 1

                # Batch flush
                await session.flush()
                await session.commit()

            logger.info("indexer.deep_scan.done", project_id=str(project_id), updated=updated)

        except Exception as exc:
            logger.error("indexer.deep_scan.failed", project_id=str(project_id), error=str(exc))

    # ── Helpers ──────────────────────────────────────────────────────────────

    async def _set_status(
        self,
        project_id: UUID,
        status: IndexStatus,
        error: str | None = None,
    ) -> None:
        try:
            async with self._session_factory() as session:
                repo = ProjectRepository(session)
                project = await repo.get_by_id(project_id)
                if project:
                    project.index_status = status
                    project.index_error = error
                await session.commit()
        except Exception as exc:
            logger.error("indexer.set_status.failed", project_id=str(project_id), error=str(exc))


# ── Module-level singleton ──────────────────────────────────────────────────

_indexer: IndexerService | None = None


def init_indexer(session_factory) -> IndexerService:
    global _indexer
    _indexer = IndexerService(session_factory)
    return _indexer


def get_indexer() -> IndexerService:
    if _indexer is None:
        msg = "IndexerService is not initialized"
        raise RuntimeError(msg)
    return _indexer
