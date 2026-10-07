from __future__ import annotations

import asyncio
import os
from collections.abc import Callable
from datetime import UTC, datetime
from uuid import UUID

from app.core.enums import IndexStatus
from app.core.logging import get_logger
from app.db.session import async_session_factory
from app.index.enrichment_queue import schedule_project_enrichment
from app.index.scan_queue import enqueue_local_scan, mark_job_failed, mark_job_skipped
from app.intelligence.dependencies import get_intelligence_repository
from app.intelligence.services import IngestService, ScanService
from app.repositories.project_repository import ProjectRepository

logger = get_logger(__name__)

_pending_scan_tasks: set[asyncio.Task] = set()


def _track_task(task: asyncio.Task) -> None:
    _pending_scan_tasks.add(task)

    def _done(done: asyncio.Task) -> None:
        _pending_scan_tasks.discard(done)
        if done.cancelled():
            return
        exc = done.exception()
        if exc is not None:
            logger.error("project.scan_task_crashed", error=str(exc))

    task.add_done_callback(_done)


def _indexing_disabled() -> bool:
    return os.getenv("PRISM_DISABLE_BACKGROUND_SCAN") == "1"


async def _apply_partial_counts(project_id: UUID, files_done: int, symbols_done: int) -> None:
    async with async_session_factory() as session:
        projects = ProjectRepository(session)
        project = await projects.get_by_id(project_id)
        if project is None or project.index_status == IndexStatus.CANCELLED.value:
            return
        project.file_count = files_done
        project.symbol_count = symbols_done
        await session.commit()


def _make_structural_progress_reporter(
    project_id: UUID, loop: asyncio.AbstractEventLoop
) -> Callable[[int, int], None]:
    """Best-effort progress beacon: lets the UI see file/symbol counts climb
    while apply_structural_batch is still mid-transaction, instead of jumping
    from 0 to final only once the whole batch commits."""

    def _on_progress(files_done: int, symbols_done: int) -> None:
        future = asyncio.run_coroutine_threadsafe(
            _apply_partial_counts(project_id, files_done, symbols_done), loop
        )
        future.add_done_callback(
            lambda f: f.exception() is not None
            and logger.warning(
                "project.scan_progress_report_failed",
                project_id=str(project_id),
                error=str(f.exception()),
            )
        )

    return _on_progress


async def run_initial_scan(
    project_id: UUID,
    root_path: str,
    *,
    job_id: UUID | None = None,
) -> str:
    async with async_session_factory() as session:
        projects = ProjectRepository(session)
        try:
            project = await projects.get_by_id(project_id)
            if project is None or project.index_status == IndexStatus.CANCELLED.value:
                if job_id is not None:
                    await mark_job_skipped(job_id, "Project indexing cancelled")
                return "cancelled"
            payload = await asyncio.to_thread(
                ScanService().build_index_payload,
                project_id=project_id,
                root_path=root_path,
            )
            intel_repo = get_intelligence_repository()
            index_generation, batch_seq = intel_repo.allocate_next_index(
                str(project_id), source_stream="local"
            )
            ingest = IngestService(intel_repo)
            progress_reporter = _make_structural_progress_reporter(
                project_id, asyncio.get_running_loop()
            )
            file_count, symbol_count = await asyncio.to_thread(
                ingest.apply_structural_batch,
                project_id=project_id,
                batch_seq=batch_seq,
                merkle_root=payload["merkle_root"],
                index_generation=index_generation,
                status=IndexStatus.READY_STRUCTURAL.value,
                deleted_paths=[],
                deleted_symbol_ids=[],
                renames=[],
                files=payload["files"],
                symbols=payload["symbols"],
                edges=payload["edges"],
                source_stream="local",
                file_sources=payload.get("file_sources"),
                precise_symbols=payload.get("precise_symbols"),
                precise_occurrences=payload.get("precise_occurrences"),
                replace_snapshot=True,
                on_progress=progress_reporter,
            )
            if ingest.last_retired_symbol_ids:
                await ingest._delete_vectors(ingest.last_retired_symbol_ids)

            try:
                from app.intelligence.idf_stats import refresh_project_idf

                await asyncio.to_thread(refresh_project_idf, intel_repo, str(project_id))
            except Exception as exc:
                logger.warning("index.idf_refresh_failed", project_id=str(project_id), error=str(exc))

            project = await projects.get_by_id(project_id)
            if project is None:
                return "failed"
            if project.index_status == IndexStatus.CANCELLED.value:
                if job_id is not None:
                    await mark_job_skipped(job_id, "Project indexing cancelled")
                return "cancelled"

            project.merkle_root = payload["merkle_root"]
            project.index_generation = index_generation
            project.file_count = file_count
            project.symbol_count = symbol_count
            project.index_status = IndexStatus.INDEXING_STRUCTURAL.value
            project.index_error = None
            project.last_synced_at = datetime.now(UTC)
            await session.commit()
            await schedule_project_enrichment(
                project_id, index_generation=index_generation, batch_seq=batch_seq
            )
            return "completed"
        except Exception as exc:
            logger.exception("project.scan_failed", project_id=str(project_id))
            await session.rollback()
            async with async_session_factory() as err_session:
                err_projects = ProjectRepository(err_session)
                project = await err_projects.get_by_id(project_id)
                if project is not None:
                    project.index_status = IndexStatus.FAILED.value
                    project.index_error = str(exc)[:2000]
                    await err_session.commit()
            if job_id is not None:
                await mark_job_failed(job_id, str(exc))
            return "failed"


async def schedule_initial_scan(
    project_id: UUID,
    root_path: str,
    *,
    force: bool = False,
) -> None:
    """Enqueue a local/manual scan on the scan worker."""
    if _indexing_disabled():
        return
    await enqueue_local_scan(project_id=project_id, root_path=root_path, force=force)


def spawn_initial_scan(project_id: UUID, root_path: str, *, force: bool = False) -> None:
    """Non-blocking enqueue from an already-running event loop (e.g. service layer)."""
    if _indexing_disabled():
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        logger.error("project.scan_spawn_no_loop", project_id=str(project_id))
        return
    task = loop.create_task(
        enqueue_local_scan(project_id=project_id, root_path=root_path, force=force),
        name=f"initial-scan-enqueue:{project_id}",
    )
    _track_task(task)
