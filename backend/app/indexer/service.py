"""Codebase Indexer Service — Structural-only pipeline.

Two-stage pipeline (no LLM, no Qdrant bulk indexing):
    Stage 1: Fast inventory — file walk, hash, language detection
    Stage 2: Structural parse — symbol extraction, imports, dependency graph

Symbols are denormalized into project_symbols for fast query-time search.

Design principles:
    - No LLM calls at index time. All reasoning happens per-task in the synthesis engine.
    - All stages run as asyncio tasks (no Celery required).
    - Incremental: only changed files (by content hash) are re-processed.
    - project_symbols table is kept in sync on every file update.
"""
from __future__ import annotations

import asyncio
import base64
from collections import Counter
from datetime import UTC, datetime
from uuid import UUID

from app.config import settings
from app.core.enums import IndexStatus, is_index_ready
from app.core.logging import get_logger
from app.indexer.scanner import ScannedFile, scan_directory
from app.indexer.structural_parser import imports_to_json, parse_file, symbols_to_json
from app.indexer.graph_builder import build_edges_batch, delete_edges_for_paths, replace_edges_for_paths
from app.indexer.graph_rebuild import rebuild_project_graph
from app.indexer.stack_detector import detect_stack
from app.repositories.project_repository import (
    ProjectFileRepository,
    ProjectRepository,
    ProjectSymbolRepository,
)
from app.schemas.bridge_index import RemoteFileEntry
from app.services.path_mapper import path_mapper

logger = get_logger(__name__)


class IndexerService:
    """Coordinate project scanning. Uses asyncio tasks — fire-and-forget."""

    def __init__(self, session_factory) -> None:
        self._session_factory = session_factory
        self._remote_scan_paths: dict[UUID, set[str]] = {}

    # ── Public API ────────────────────────────────────────────────────────────

    async def enqueue_scan(
        self,
        project_id: UUID,
        root_path: str,
        host_root: str | None = None,
    ) -> None:
        """Start a structural scan in the background (local or remote)."""
        host = host_root or root_path
        if path_mapper.needs_remote_index(host, root_path):
            asyncio.create_task(
                self._await_remote_index(project_id, host),
                name=f"remote_wait:{project_id}",
            )
            return
        asyncio.create_task(
            self._structural_scan(project_id, root_path),
            name=f"scan:{project_id}",
        )

    # Keep legacy name so existing callers (registry, bridge) don't break.
    async def enqueue_fast_scan(
        self,
        project_id: UUID,
        root_path: str,
        host_root: str | None = None,
    ) -> None:
        await self.enqueue_scan(project_id, root_path, host_root)

    # enqueue_deep_scan kept for API compat — now does the same structural scan.
    async def enqueue_deep_scan(
        self,
        project_id: UUID,
        root_path: str,
        host_root: str | None = None,
    ) -> None:
        await self.enqueue_scan(project_id, root_path, host_root)

    async def report_remote_index_error(self, project_id: UUID, message: str) -> None:
        async with self._session_factory() as session:
            repo = ProjectRepository(session)
            project = await repo.get_by_id(project_id)
            if project is None:
                return
            project.index_status = IndexStatus.FAILED
            project.index_error = message[:4000]
            stack = dict(project.stack_json or {})
            stack["pending_remote_scan"] = False
            project.stack_json = stack
            await session.commit()
        logger.warning("indexer.remote.error", project_id=str(project_id), error=message[:500])

    async def ingest_remote_batch(
        self,
        project_id: UUID,
        host_root: str,
        files: list[RemoteFileEntry],
        *,
        done: bool = False,
        deep: bool = False,  # kept for API compat, ignored
        batch_index: int = 0,
        total_batches: int | None = None,
        deleted_paths: list[str] | None = None,
    ) -> tuple[int, str]:
        """Process a batch of files pushed by the Bridge. Returns (file_count, index_status)."""
        prior_status: str | None = None
        if batch_index == 0:
            async with self._session_factory() as session:
                repo = ProjectRepository(session)
                project = await repo.get_by_id(project_id)
                if project:
                    prior_status = project.index_status
                    project.index_error = None
                await session.commit()
            if done or not is_index_ready(prior_status):
                await self._set_status(project_id, IndexStatus.INDEXING_FAST)

        scanned: list[ScannedFile] = []
        contents: dict[str, bytes] = {}
        path_set = self._remote_scan_paths.setdefault(project_id, set())

        for entry in files:
            rel = entry.path.replace("\\", "/").lstrip("/")
            path_set.add(rel)
            content: bytes | None = None
            if entry.content_b64:
                try:
                    content = base64.b64decode(entry.content_b64)
                except Exception:
                    logger.warning("indexer.remote.decode_failed", path=rel, project_id=str(project_id))
                    continue
            scanned.append(ScannedFile(path=rel, language=entry.language, content_hash=entry.content_hash))
            if content is not None:
                contents[rel] = content
                asyncio.create_task(_cache_remote_content(project_id, rel, content))

        norm_deleted = [
            p.replace("\\", "/").lstrip("/")
            for p in (deleted_paths or [])
            if p
        ]
        if norm_deleted:
            await self._remove_paths(project_id, norm_deleted)
            for p in norm_deleted:
                path_set.discard(p)

        file_count, _ = await self._upsert_scanned_files(
            project_id,
            scanned,
            contents,
            finalize=done,
            all_paths=path_set if done else None,
        )

        if done:
            self._remote_scan_paths.pop(project_id, None)

        index_status = prior_status or IndexStatus.INDEXING_FAST
        if not done and is_index_ready(prior_status):
            index_status = prior_status
            async with self._session_factory() as session:
                repo = ProjectRepository(session)
                project = await repo.get_by_id(project_id)
                if project:
                    project.last_synced_at = datetime.now(UTC)
                await session.commit()
        elif done:
            index_status = IndexStatus.READY_FAST
            async with self._session_factory() as session:
                repo = ProjectRepository(session)
                project = await repo.get_by_id(project_id)
                if project:
                    project.index_status = IndexStatus.READY_FAST
                    project.last_synced_at = datetime.now(UTC)
                    project.index_error = None
                    stack = dict(project.stack_json or {})
                    stack["index_mode"] = "remote"
                    stack["pending_remote_scan"] = False
                    project.stack_json = stack
                await session.commit()

            logger.info(
                "indexer.remote.done",
                project_id=str(project_id),
                file_count=file_count,
                batches=total_batches,
            )

        return file_count, index_status

    async def _await_remote_index(self, project_id: UUID, host_root: str) -> None:
        await self._set_status(project_id, IndexStatus.INDEXING_FAST)
        async with self._session_factory() as session:
            repo = ProjectRepository(session)
            project = await repo.get_by_id(project_id)
            if project:
                stack = dict(project.stack_json or {})
                stack["index_mode"] = "remote"
                stack["pending_remote_scan"] = True
                project.stack_json = stack
            await session.commit()
        logger.info("indexer.remote.pending", project_id=str(project_id), host_root=host_root)

    async def index_changed_file(
        self,
        project_id: UUID,
        rel_path: str,
        content: bytes,
        language: str | None,
        content_hash: str,
    ) -> None:
        """Structural update for a single changed file (symbols + edges + symbol index)."""
        rel_path = rel_path.replace("\\", "/").lstrip("/")
        async with self._session_factory() as session:
            file_repo = ProjectFileRepository(session)
            existing = await file_repo.list_for_project(project_id, limit=50000)
            all_paths = {f.path for f in existing}
            all_paths.add(rel_path)

        contents = {rel_path: content}
        scanned = [ScannedFile(path=rel_path, language=language, content_hash=content_hash)]
        await self._upsert_scanned_files(
            project_id,
            scanned,
            contents,
            finalize=False,
            all_paths=None,
            known_paths=all_paths,
        )

    async def remove_indexed_paths(self, project_id: UUID, paths: list[str]) -> None:
        await self._remove_paths(project_id, paths)

    # kept for bridge event_handler compat — now a no-op
    async def enqueue_file_deep_index(
        self,
        project_id: UUID,
        rel_path: str,
        content: bytes,
        language: str | None,
    ) -> None:
        pass

    # ── Core structural scan ──────────────────────────────────────────────────

    async def _structural_scan(self, project_id: UUID, root_path: str) -> None:
        logger.info("indexer.scan.started", project_id=str(project_id), root=root_path)
        try:
            await self._set_status(project_id, IndexStatus.INDEXING_FAST)

            files: list[ScannedFile] = await asyncio.to_thread(scan_directory, root_path)
            logger.info("indexer.scan.walked", project_id=str(project_id), count=len(files))

            import pathlib
            contents: dict[str, bytes] = {}
            for f in files:
                abs_path = pathlib.Path(root_path) / f.path
                try:
                    contents[f.path] = abs_path.read_bytes()
                except (OSError, PermissionError):
                    continue

            all_path_set = {f.path for f in files}
            file_count, _ = await self._upsert_scanned_files(
                project_id, files, contents, finalize=True, all_paths=all_path_set
            )

            logger.info("indexer.scan.done", project_id=str(project_id), file_count=file_count)

        except Exception as exc:
            logger.error("indexer.scan.failed", project_id=str(project_id), error=str(exc))
            await self._set_status(project_id, IndexStatus.FAILED, error=str(exc))

    async def _upsert_scanned_files(
        self,
        project_id: UUID,
        files: list[ScannedFile],
        contents: dict[str, bytes],
        *,
        finalize: bool,
        all_paths: set[str] | None = None,
        known_paths: set[str] | None = None,
    ) -> tuple[int, list[tuple[ScannedFile, bytes]]]:
        """Stage 2 upsert — parse + write files + symbols + edges."""
        async with self._session_factory() as session:
            file_repo = ProjectFileRepository(session)
            proj_repo = ProjectRepository(session)
            sym_repo = ProjectSymbolRepository(session)

            existing_files = await file_repo.list_for_project(project_id, limit=50000)
            existing_hashes: dict[str, str] = {
                ef.path: ef.content_hash
                for ef in existing_files
                if ef.content_hash
            }

            path_universe = known_paths or all_paths or {f.path for f in existing_files}
            path_universe = set(path_universe)
            for f in files:
                path_universe.add(f.path)

            changed_files: list[tuple[ScannedFile, bytes]] = []
            parse_results = []

            for f in files:
                content = contents.get(f.path)
                if content is None:
                    continue

                parse_result = await asyncio.to_thread(
                    parse_file, f.path, f.language, content, all_paths=path_universe
                )
                parse_results.append(parse_result)

                await file_repo.upsert(
                    project_id=project_id,
                    path=f.path,
                    language=f.language,
                    content_hash=f.content_hash,
                    symbol_count=len(parse_result.symbols),
                    symbols_json=symbols_to_json(parse_result.symbols),
                    imports_json=imports_to_json(parse_result.imports),
                    domain=parse_result.domain,
                )

                # Denormalize symbols into project_symbols for fast retrieval
                if existing_hashes.get(f.path) != f.content_hash:
                    changed_files.append((f, content))
                    sym_payload = symbols_to_json(parse_result.symbols) or {}
                    syms = sym_payload.get("symbols", [])
                    await sym_repo.upsert_for_file(
                        project_id, f.path, syms, f.content_hash
                    )

            if parse_results:
                edges_batch = build_edges_batch(parse_results, path_universe)
                await replace_edges_for_paths(
                    session,
                    project_id,
                    {pr.path for pr in parse_results},
                    edges_batch,
                )

            if finalize:
                current_paths = all_paths if all_paths is not None else {f.path for f in files}
                stale = [ef for ef in existing_files if ef.path not in current_paths]
                if stale:
                    from sqlalchemy import delete
                    from app.db.models.project import ProjectFile

                    stale_paths = {ef.path for ef in stale}
                    stale_ids = [ef.id for ef in stale]
                    await session.execute(
                        delete(ProjectFile).where(ProjectFile.id.in_(stale_ids))
                    )
                    await delete_edges_for_paths(session, project_id, stale_paths)
                    await sym_repo.delete_for_paths(project_id, stale_paths)
                    logger.info(
                        "indexer.scan.stale_removed",
                        project_id=str(project_id),
                        count=len(stale),
                    )

            project = await proj_repo.get_by_id(project_id)
            if project:
                if finalize:
                    total = len(all_paths) if all_paths is not None else len(files)
                    project.file_count = total
                    project.index_status = IndexStatus.READY_FAST
                    project.last_synced_at = datetime.now(UTC)
                    project.index_error = None
                    all_files = await file_repo.list_for_project(project_id, limit=50000)
                    lang_counts = Counter(f.language for f in all_files if f.language)
                    prev_mode = (project.stack_json or {}).get("index_mode", "local")
                    stack = detect_stack(
                        current_paths,
                        lang_counts,
                        {k: v for k, v in contents.items() if k in current_paths},
                    )
                    project.stack_json = {
                        **(project.stack_json or {}),
                        **stack.to_json(),
                        "index_mode": prev_mode,
                        "parse_version": 2,
                    }
                    edge_count = await rebuild_project_graph(session, project_id)
                    logger.info(
                        "indexer.graph.rebuilt",
                        project_id=str(project_id),
                        edges=edge_count,
                    )
                    # Backfill project_symbols from symbols_json for all indexed files
                    all_files = await file_repo.list_for_project(project_id, limit=50000)
                    for f in all_files:
                        if not f.symbols_json:
                            continue
                        syms = (f.symbols_json or {}).get("symbols", [])
                        await sym_repo.upsert_for_file(
                            project_id, f.path, syms, f.content_hash or ""
                        )
                else:
                    all_files = await file_repo.list_for_project(project_id, limit=50000)
                    project.file_count = len(all_files)

            await session.commit()

        return (len(all_paths) if finalize and all_paths is not None else len(files)), changed_files

    async def _remove_paths(self, project_id: UUID, paths: list[str]) -> None:
        norm = [p.replace("\\", "/").lstrip("/") for p in paths if p]
        if not norm:
            return
        norm_set = set(norm)
        async with self._session_factory() as session:
            file_repo = ProjectFileRepository(session)
            proj_repo = ProjectRepository(session)
            sym_repo = ProjectSymbolRepository(session)
            removed = await file_repo.delete_paths(project_id, norm)
            await delete_edges_for_paths(session, project_id, norm_set)
            await sym_repo.delete_for_paths(project_id, norm_set)
            project = await proj_repo.get_by_id(project_id)
            if project and removed:
                all_files = await file_repo.list_for_project(project_id, limit=50000)
                project.file_count = len(all_files)
                project.last_synced_at = datetime.now(UTC)
            await session.commit()
        logger.info("indexer.paths_removed", project_id=str(project_id), count=len(norm))

    async def _set_status(
        self,
        project_id: UUID,
        status: str,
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


async def _cache_remote_content(project_id: UUID, path: str, content: bytes) -> None:
    try:
        from app.sync.content_cache import cache_file_content
        await cache_file_content(project_id, path, content)
    except Exception:
        pass


# ── Module-level singleton ────────────────────────────────────────────────────

_indexer: IndexerService | None = None


def init_indexer(session_factory) -> IndexerService:
    global _indexer
    _indexer = IndexerService(session_factory)
    return _indexer


def get_indexer() -> IndexerService:
    if _indexer is None:
        raise RuntimeError("IndexerService is not initialized")
    return _indexer
