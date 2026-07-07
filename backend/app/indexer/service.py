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
from collections import Counter
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.enums import IndexStatus
from app.core.logging import get_logger
from app.indexer.chunker import chunk_file
from app.indexer.scanner import ScannedFile, scan_directory
from app.indexer.structural_parser import parse_file
from app.repositories.project_repository import ProjectFileRepository, ProjectRepository

logger = get_logger(__name__)


class IndexerService:
    """Coordinate project scanning. Uses asyncio tasks — fire-and-forget."""

    def __init__(self, session_factory) -> None:
        self._session_factory = session_factory

    # ── Public API ────────────────────────────────────────────────────────────

    async def enqueue_fast_scan(self, project_id: UUID, root_path: str) -> None:
        """Start a fast scan (stages 1+2) in the background."""
        asyncio.create_task(
            self._fast_scan(project_id, root_path),
            name=f"fast_scan:{project_id}",
        )

    async def enqueue_deep_scan(self, project_id: UUID, root_path: str) -> None:
        """Start a full deep scan (stages 1-4) in the background."""
        asyncio.create_task(
            self._deep_scan(project_id, root_path),
            name=f"deep_scan:{project_id}",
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

    # ── Stage 1+2: Fast scan ─────────────────────────────────────────────────

    async def _fast_scan(self, project_id: UUID, root_path: str) -> None:
        logger.info("indexer.fast_scan.started", project_id=str(project_id), root=root_path)
        try:
            await self._set_status(project_id, IndexStatus.INDEXING_FAST)

            # Stage 1: directory walk (in thread)
            files: list[ScannedFile] = await asyncio.to_thread(scan_directory, root_path)
            logger.info("indexer.fast_scan.walked", project_id=str(project_id), count=len(files))

            # Stage 2: structural parse + upsert
            import pathlib

            async with self._session_factory() as session:
                file_repo = ProjectFileRepository(session)
                proj_repo = ProjectRepository(session)

                existing_hashes: dict[str, str] = {}
                existing_files = await file_repo.list_for_project(project_id, limit=10000)
                for ef in existing_files:
                    if ef.content_hash:
                        existing_hashes[ef.path] = ef.content_hash

                changed_files: list[tuple[ScannedFile, bytes]] = []
                project_for_profile = None
                sample_paths: list[str] = []
                lang_breakdown: dict[str, int] = {}

                for f in files:
                    abs_path = pathlib.Path(root_path) / f.path
                    try:
                        content = abs_path.read_bytes()
                    except (OSError, PermissionError):
                        continue

                    # Stage 2: parse symbols
                    parse_result = await asyncio.to_thread(parse_file, f.path, f.language, content)

                    await file_repo.upsert(
                        project_id=project_id,
                        path=f.path,
                        language=f.language,
                        content_hash=f.content_hash,
                        summary=parse_result.summary or None,
                        symbol_count=len(parse_result.symbols),
                        symbols_json={
                            "symbols": [
                                {"name": s.name, "kind": s.kind, "line": s.line}
                                for s in parse_result.symbols
                            ]
                        } if parse_result.symbols else None,
                        domain=parse_result.domain,
                    )

                    if existing_hashes.get(f.path) != f.content_hash:
                        changed_files.append((f, content))

                # Remove stale files (files that existed before but not now)
                current_paths = {f.path for f in files}
                stale = [ef for ef in existing_files if ef.path not in current_paths]
                if stale:
                    from sqlalchemy import delete
                    from app.db.models.project import ProjectFile
                    stale_ids = [ef.id for ef in stale]
                    await session.execute(
                        delete(ProjectFile).where(ProjectFile.id.in_(stale_ids))
                    )
                    logger.info(
                        "indexer.fast_scan.stale_removed",
                        project_id=str(project_id),
                        count=len(stale),
                    )

                project = await proj_repo.get_by_id(project_id)
                if project:
                    project.file_count = len(files)
                    project.index_status = IndexStatus.READY_FAST
                    project.last_synced_at = datetime.now(UTC)
                    project.index_error = None

                    # Infer stack if not set
                    if not project.stack_json:
                        lang_counts = Counter(f.language for f in files if f.language)
                        project.stack_json = {
                            "languages": dict(lang_counts.most_common(10)),
                            "inferred": True,
                        }

                await session.commit()

                # Capture data for profile generation outside session
                project_for_profile = project
                sample_paths = [f.path for f in files[:50]]
                lang_breakdown = dict(Counter(f.language for f in files if f.language).most_common(10))

            logger.info(
                "indexer.fast_scan.done",
                project_id=str(project_id),
                file_count=len(files),
                changed=len(changed_files),
            )

            # Build project profile (async, non-blocking)
            if settings.google_api_key and project_for_profile:
                asyncio.create_task(
                    self._build_profile(
                        project_id,
                        root_path,
                        len(files),
                        lang_breakdown,
                        sample_paths,
                    ),
                    name=f"profile:{project_id}",
                )

            # Fire deep scan for changed files (stages 3+4) if API key is set
            if changed_files and settings.google_api_key:
                asyncio.create_task(
                    self._enrich_changed_files(project_id, changed_files),
                    name=f"enrich:{project_id}",
                )

        except Exception as exc:
            logger.error("indexer.fast_scan.failed", project_id=str(project_id), error=str(exc))
            await self._set_status(project_id, IndexStatus.FAILED, error=str(exc))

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
                    symbols_json={
                        "symbols": [
                            {"name": s.name, "kind": s.kind, "line": s.line}
                            for s in parse_result.symbols
                        ]
                    } if parse_result.symbols else None,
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
