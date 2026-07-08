"""F18 — Codebase Indexer Service.

Four-stage pipeline:
    Stage 1: Fast inventory — file walk, hash, language detection (no LLM)
    Stage 2: Structural parse — symbol extraction via tree-sitter or regex
    Stage 3: LLM summaries — per-file summaries via Gemini Flash (batched)
    Stage 4: Embeddings — chunk + embed into Qdrant (incremental)

Design principles:
    - Stages 1-2 are always run (fast, no external deps).
    - Stages 3-4 are run only if GOOGLE_API_KEY is set.
    - All stages run as asyncio tasks (no Celery required).
    - Incremental: only changed files (by content hash) are re-processed.
    - File-level deep index can be triggered for a single file.
"""
from __future__ import annotations

import asyncio
import base64
from collections import Counter
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.enums import IndexStatus
from app.core.logging import get_logger
from app.indexer.chunker import chunk_file
from app.indexer.scanner import ScannedFile, scan_directory
from app.indexer.structural_parser import imports_to_json, parse_file, symbols_to_json
from app.indexer.graph_builder import build_edges_batch, delete_edges_for_paths, replace_edges_for_paths
from app.indexer.graph_rebuild import rebuild_project_graph
from app.indexer.stack_detector import detect_stack
from app.repositories.project_repository import ProjectFileRepository, ProjectRepository
from app.schemas.bridge_index import RemoteFileEntry
from app.services.path_mapper import path_mapper

logger = get_logger(__name__)


class IndexerService:
    """Coordinate project scanning. Uses asyncio tasks — fire-and-forget."""

    def __init__(self, session_factory) -> None:
        self._session_factory = session_factory
        self._remote_scan_paths: dict[UUID, set[str]] = {}

    # ── Public API ────────────────────────────────────────────────────────────

    async def enqueue_fast_scan(self, project_id: UUID, root_path: str, host_root: str | None = None) -> None:
        """Start a fast scan (stages 1+2) in the background."""
        host = host_root or root_path
        if path_mapper.needs_remote_index(host, root_path):
            asyncio.create_task(
                self._await_remote_index(project_id, host, deep=False),
                name=f"remote_wait:{project_id}",
            )
            return
        asyncio.create_task(
            self._fast_scan(project_id, root_path),
            name=f"fast_scan:{project_id}",
        )

    async def enqueue_deep_scan(self, project_id: UUID, root_path: str, host_root: str | None = None) -> None:
        """Start a full deep scan (stages 1-4) in the background."""
        host = host_root or root_path
        if path_mapper.needs_remote_index(host, root_path):
            asyncio.create_task(
                self._await_remote_index(project_id, host, deep=True),
                name=f"remote_wait_deep:{project_id}",
            )
            return
        asyncio.create_task(
            self._deep_scan(project_id, root_path),
            name=f"deep_scan:{project_id}",
        )

    async def report_remote_index_error(self, project_id: UUID, message: str) -> None:
        """Record a remote indexing failure reported by the Bridge."""
        async with self._session_factory() as session:
            repo = ProjectRepository(session)
            project = await repo.get_by_id(project_id)
            if project is None:
                return
            project.index_status = IndexStatus.FAILED
            project.index_error = message[:4000]
            stack = dict(project.stack_json or {})
            stack["pending_remote_scan"] = False
            stack.pop("pending_remote_deep", None)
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
        deep: bool = False,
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
            # Full remote scan: show indexing. Incremental delta: keep ready_fast/ready.
            if done or prior_status not in (IndexStatus.READY_FAST, IndexStatus.READY):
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
            scanned.append(
                ScannedFile(path=rel, language=entry.language, content_hash=entry.content_hash)
            )
            if content is not None:
                contents[rel] = content

        norm_deleted = [
            p.replace("\\", "/").lstrip("/")
            for p in (deleted_paths or [])
            if p
        ]
        if norm_deleted:
            await self._remove_paths(project_id, norm_deleted)
            for p in norm_deleted:
                path_set.discard(p)

        file_count, changed_files = await self._upsert_scanned_files(
            project_id,
            scanned,
            contents,
            finalize=done,
            all_paths=path_set if done else None,
        )

        if done:
            self._remote_scan_paths.pop(project_id, None)

        index_status = prior_status or IndexStatus.INDEXING_FAST
        if not done and prior_status in (IndexStatus.READY_FAST, IndexStatus.READY):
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
                    stack.pop("pending_remote_deep", None)
                    project.stack_json = stack
                await session.commit()

            if changed_files and settings.google_api_key and deep:
                asyncio.create_task(
                    self._enrich_changed_files(project_id, changed_files),
                    name=f"remote_enrich:{project_id}",
                )
            elif changed_files and settings.google_api_key and not deep:
                # Fast scan still triggers enrichment for changed files when API key set
                asyncio.create_task(
                    self._enrich_changed_files(project_id, changed_files),
                    name=f"remote_enrich:{project_id}",
                )

            async with self._session_factory() as session:
                repo = ProjectRepository(session)
                project = await repo.get_by_id(project_id)
                sample_paths = [f.path for f in scanned[:50]]
                lang_breakdown: dict[str, int] = {}
                if project and project.stack_json:
                    lang_breakdown = (project.stack_json or {}).get("languages", {})

            if settings.google_api_key and done:
                asyncio.create_task(
                    self._build_profile(
                        project_id,
                        host_root,
                        file_count,
                        lang_breakdown,
                        sample_paths,
                    ),
                    name=f"profile:{project_id}",
                )

            logger.info(
                "indexer.remote.done",
                project_id=str(project_id),
                file_count=file_count,
                batches=total_batches,
                deep=deep,
            )

        return file_count, index_status

    async def _await_remote_index(self, project_id: UUID, host_root: str, deep: bool) -> None:
        """Mark project as waiting for Bridge to push index batches."""
        await self._set_status(project_id, IndexStatus.INDEXING_FAST)
        async with self._session_factory() as session:
            repo = ProjectRepository(session)
            project = await repo.get_by_id(project_id)
            if project:
                stack = dict(project.stack_json or {})
                stack["index_mode"] = "remote"
                stack["pending_remote_scan"] = True
                stack["pending_remote_deep"] = deep
                project.stack_json = stack
            await session.commit()
        logger.info(
            "indexer.remote.pending",
            project_id=str(project_id),
            host_root=host_root,
            deep=deep,
        )

    async def enqueue_file_deep_index(
        self,
        project_id: UUID,
        rel_path: str,
        content: bytes,
        language: str | None,
    ) -> None:
        """Deep-index a single changed file (stages 2-4) in the background."""
        asyncio.create_task(
            self._file_deep_index(project_id, rel_path, content, language),
            name=f"file_deep:{project_id}:{rel_path[:40]}",
        )

    async def index_changed_file(
        self,
        project_id: UUID,
        rel_path: str,
        content: bytes,
        language: str | None,
        content_hash: str,
    ) -> None:
        """Unified fast-index update for a single changed file."""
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

    # ── Stage 1+2: Fast scan ─────────────────────────────────────────────────

    async def _fast_scan(self, project_id: UUID, root_path: str) -> None:
        logger.info("indexer.fast_scan.started", project_id=str(project_id), root=root_path)
        try:
            await self._set_status(project_id, IndexStatus.INDEXING_FAST)

            files: list[ScannedFile] = await asyncio.to_thread(scan_directory, root_path)
            logger.info("indexer.fast_scan.walked", project_id=str(project_id), count=len(files))

            import pathlib

            contents: dict[str, bytes] = {}
            for f in files:
                abs_path = pathlib.Path(root_path) / f.path
                try:
                    contents[f.path] = abs_path.read_bytes()
                except (OSError, PermissionError):
                    continue

            all_path_set = {f.path for f in files}
            file_count, changed_files = await self._upsert_scanned_files(
                project_id, files, contents, finalize=True, all_paths=all_path_set
            )

            project = None
            sample_paths = [f.path for f in files[:50]]
            lang_breakdown: dict[str, int] = {}
            async with self._session_factory() as session:
                proj_repo = ProjectRepository(session)
                project = await proj_repo.get_by_id(project_id)
                if project and project.stack_json:
                    lang_breakdown = (project.stack_json or {}).get("languages", {})

            logger.info(
                "indexer.fast_scan.done",
                project_id=str(project_id),
                file_count=file_count,
                changed=len(changed_files),
            )

            if settings.google_api_key and project:
                asyncio.create_task(
                    self._build_profile(
                        project_id,
                        root_path,
                        file_count,
                        lang_breakdown,
                        sample_paths,
                    ),
                    name=f"profile:{project_id}",
                )

            if changed_files and settings.google_api_key:
                asyncio.create_task(
                    self._enrich_changed_files(project_id, changed_files),
                    name=f"enrich:{project_id}",
                )

        except Exception as exc:
            logger.error("indexer.fast_scan.failed", project_id=str(project_id), error=str(exc))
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
        """Stage 2 upsert for scanned files. Returns (file_count, changed_files)."""
        async with self._session_factory() as session:
            file_repo = ProjectFileRepository(session)
            proj_repo = ProjectRepository(session)

            existing_files = await file_repo.list_for_project(project_id, limit=50000)
            existing_hashes: dict[str, str] = {}
            for ef in existing_files:
                if ef.content_hash:
                    existing_hashes[ef.path] = ef.content_hash

            path_universe = known_paths or all_paths or {f.path for f in existing_files}
            path_universe = set(path_universe)
            for f in files:
                path_universe.add(f.path)

            changed_files: list[tuple[ScannedFile, bytes]] = []
            parse_results = []
            edges_batch = []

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
                    summary=parse_result.summary or None,
                    symbol_count=len(parse_result.symbols),
                    symbols_json=symbols_to_json(parse_result.symbols),
                    imports_json=imports_to_json(parse_result.imports),
                    domain=parse_result.domain,
                )

                if existing_hashes.get(f.path) != f.content_hash:
                    changed_files.append((f, content))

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
                else:
                    all_files = await file_repo.list_for_project(project_id, limit=50000)
                    project.file_count = len(all_files)

            await session.commit()

        return (len(all_paths) if finalize and all_paths is not None else len(files)), changed_files

    async def _remove_paths(self, project_id: UUID, paths: list[str]) -> None:
        norm = [p.replace("\\", "/").lstrip("/") for p in paths if p]
        if not norm:
            return
        async with self._session_factory() as session:
            file_repo = ProjectFileRepository(session)
            proj_repo = ProjectRepository(session)
            removed = await file_repo.delete_paths(project_id, norm)
            await delete_edges_for_paths(session, project_id, set(norm))
            project = await proj_repo.get_by_id(project_id)
            if project and removed:
                all_files = await file_repo.list_for_project(project_id, limit=50000)
                project.file_count = len(all_files)
                project.last_synced_at = datetime.now(UTC)
            await session.commit()
        logger.info("indexer.paths_removed", project_id=str(project_id), count=len(norm))

    # ── Stage 3+4: Deep scan ─────────────────────────────────────────────────

    async def _deep_scan(self, project_id: UUID, root_path: str) -> None:
        """Full reindex: scan + parse + summarize + embed everything."""
        logger.info("indexer.deep_scan.started", project_id=str(project_id))
        try:
            # First do fast scan to ensure everything is fresh
            await self._fast_scan(project_id, root_path)
            # _fast_scan will trigger _enrich_changed_files for changed files
        except Exception as exc:
            logger.error("indexer.deep_scan.failed", project_id=str(project_id), error=str(exc))

    async def _enrich_changed_files(
        self,
        project_id: UUID,
        changed_files: list[tuple[ScannedFile, bytes]],
    ) -> None:
        """Stage 3+4: summarize and embed changed files."""
        logger.info(
            "indexer.enrich.started",
            project_id=str(project_id),
            count=len(changed_files),
        )
        await self._set_status(project_id, IndexStatus.INDEXING_DEEP)

        try:
            from app.indexer.embedder import embed_chunks
            from app.indexer.init_qdrant import delete_file_vectors
            from app.indexer.summarizer import summarize_batch

            # Build batch for summarizer
            batch = []
            for f, content in changed_files:
                parse_result = await asyncio.to_thread(parse_file, f.path, f.language, content)
                batch.append({
                    "path": f.path,
                    "language": f.language,
                    "domain": parse_result.domain,
                    "symbols": parse_result.symbol_names,
                    "content": content,
                })

            # Get summaries (concurrent, rate-limited)
            summaries = await summarize_batch(batch)

            # Embed each file: delete old vectors first, then chunk + parallel embed
            embed_tasks: list[tuple[str, object]] = []
            for f, content in changed_files:
                await delete_file_vectors(str(project_id), f.path)
                chunks = chunk_file(f.path, f.language, content)
                if chunks:
                    embed_tasks.append(
                        (f.path, embed_chunks(str(project_id), chunks, f.content_hash))
                    )

            embed_results_raw = await asyncio.gather(
                *[task for _, task in embed_tasks],
                return_exceptions=True,
            )
            embed_by_path: dict[str, int] = {}
            for (path, _), result in zip(embed_tasks, embed_results_raw):
                embed_by_path[path] = result if isinstance(result, int) else 0
            total_points = sum(embed_by_path.values())

            # Update DB with summaries and embedding counts
            async with self._session_factory() as session:
                file_repo = ProjectFileRepository(session)
                proj_repo = ProjectRepository(session)

                for i, (f, _) in enumerate(changed_files):
                    summary = summaries.get(f.path)
                    point_count = embed_by_path.get(f.path, 0)
                    if summary or point_count:
                        await file_repo.upsert(
                            project_id=project_id,
                            path=f.path,
                            language=f.language,
                            content_hash=f.content_hash,
                            summary=summary,
                            embedding_point_count=point_count,
                            deep_indexed=True,
                        )

                    progress = (i + 1) / len(changed_files)
                    project = await proj_repo.get_by_id(project_id)
                    if project:
                        project.deep_scan_progress = progress

                project = await proj_repo.get_by_id(project_id)
                if project:
                    project.index_status = IndexStatus.READY
                    project.deep_scan_progress = 1.0

                await session.commit()

            logger.info(
                "indexer.enrich.done",
                project_id=str(project_id),
                files=len(changed_files),
                summaries=len(summaries),
                vectors=total_points,
            )

        except Exception as exc:
            logger.error("indexer.enrich.failed", project_id=str(project_id), error=str(exc))
            await self._set_status(project_id, IndexStatus.READY_FAST)

    async def _file_deep_index(
        self,
        project_id: UUID,
        rel_path: str,
        content: bytes,
        language: str | None,
    ) -> None:
        """Deep-index a single file after a change."""
        if not settings.google_api_key:
            return

        try:
            from app.indexer.embedder import embed_chunks
            from app.indexer.init_qdrant import delete_file_vectors
            from app.indexer.summarizer import summarize_file

            parse_result = await asyncio.to_thread(parse_file, rel_path, language, content)
            summary = await summarize_file(
                path=rel_path,
                language=language,
                domain=parse_result.domain,
                symbols=parse_result.symbol_names,
                content=content,
            )

            # Remove old vectors for this file
            await delete_file_vectors(str(project_id), rel_path)

            # Embed new chunks
            chunks = chunk_file(rel_path, language, content)
            import hashlib
            content_hash = hashlib.sha256(content).hexdigest()
            point_count = await embed_chunks(str(project_id), chunks, content_hash)

            async with self._session_factory() as session:
                file_repo = ProjectFileRepository(session)
                await file_repo.upsert(
                    project_id=project_id,
                    path=rel_path,
                    language=language,
                    content_hash=content_hash,
                    summary=summary,
                    embedding_point_count=point_count,
                    deep_indexed=True,
                    symbols_json=symbols_to_json(parse_result.symbols),
                    imports_json=imports_to_json(parse_result.imports),
                    domain=parse_result.domain,
                )
                await session.commit()

            logger.debug(
                "indexer.file_deep_index.done",
                project_id=str(project_id),
                path=rel_path,
                vectors=point_count,
            )

        except Exception as exc:
            logger.warning(
                "indexer.file_deep_index.failed",
                project_id=str(project_id),
                path=rel_path,
                error=str(exc),
            )

    # ── Helpers ───────────────────────────────────────────────────────────────

    async def _build_profile(
        self,
        project_id: UUID,
        root_path: str,
        file_count: int,
        lang_breakdown: dict[str, int],
        sample_paths: list[str],
    ) -> None:
        """Generate and store LLM project profile."""
        try:
            from app.indexer.summarizer import build_project_profile

            profile = await build_project_profile(
                root_path=root_path,
                file_count=file_count,
                language_breakdown=lang_breakdown,
                sample_paths=sample_paths,
            )
            if not profile:
                return

            async with self._session_factory() as session:
                repo = ProjectRepository(session)
                project = await repo.get_by_id(project_id)
                if project:
                    project.profile_json = profile
                await session.commit()

            logger.info("indexer.profile.done", project_id=str(project_id))
        except Exception as exc:
            logger.warning("indexer.profile.failed", project_id=str(project_id), error=str(exc))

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
