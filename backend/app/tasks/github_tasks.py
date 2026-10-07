from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime
from uuid import UUID

from app.core.enums import IndexStatus
from app.core.logging import get_logger
from app.db.session import async_session_factory
from app.index.enrichment_queue import schedule_project_enrichment
from app.index.scan_queue import enqueue_github_index, mark_job_failed, mark_job_skipped
from app.intelligence.dependencies import get_intelligence_repository
from app.intelligence.services import IngestService, ScanService
from app.repositories.oauth_connection_repository import OAuthConnectionRepository
from app.repositories.project_repository import ProjectRepository
from app.services.github_service import GitHubService

logger = get_logger(__name__)

# Defense in depth if a caller schedules before commit; primary fix is explicit commit.
_PROJECT_LOOKUP_ATTEMPTS = 40
_PROJECT_LOOKUP_DELAY_SEC = 0.25
# Keep strong refs so fire-and-forget enqueue tasks are not GC'd mid-flight.
_pending_index_tasks: set[asyncio.Task] = set()


def _track_task(task: asyncio.Task) -> None:
    _pending_index_tasks.add(task)

    def _done(done: asyncio.Task) -> None:
        _pending_index_tasks.discard(done)
        if done.cancelled():
            return
        exc = done.exception()
        if exc is not None:
            logger.error("github.index_task_crashed", error=str(exc))

    task.add_done_callback(_done)


def _indexing_disabled() -> bool:
    import os

    return os.getenv("PRISM_DISABLE_BACKGROUND_SCAN") == "1"


async def _wait_for_project(project_id: UUID) -> bool:
    for attempt in range(1, _PROJECT_LOOKUP_ATTEMPTS + 1):
        async with async_session_factory() as session:
            project = await ProjectRepository(session).get_by_id(project_id)
            if project is not None:
                return True
        if attempt < _PROJECT_LOOKUP_ATTEMPTS:
            logger.warning(
                "github.index_project_not_visible",
                project_id=str(project_id),
                attempt=attempt,
            )
            await asyncio.sleep(_PROJECT_LOOKUP_DELAY_SEC)
    return False


async def _mark_index_failed(project_id: UUID, error: str) -> None:
    async with async_session_factory() as session:
        row = await ProjectRepository(session).get_by_id(project_id)
        if row is None:
            return
        if row.index_status == IndexStatus.CANCELLED.value:
            return
        row.index_status = IndexStatus.FAILED.value
        row.index_error = error[:2000]
        await session.commit()


async def _is_cancelled(project_id: UUID) -> bool:
    async with async_session_factory() as session:
        project = await ProjectRepository(session).get_by_id(project_id)
        if project is None:
            return True
        return project.index_status == IndexStatus.CANCELLED.value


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
                "github.scan_progress_report_failed",
                project_id=str(project_id),
                error=str(f.exception()),
            )
        )

    return _on_progress


def collect_matching_overlay_paths(
    intel_repo,
    parent_project_id: str,
    overlay_project_id: str,
) -> list[str]:
    parent_hash_by_path: dict[str, str] = {}
    for row in intel_repo.list_file_provenance(parent_project_id):
        digest = row.get("remote_hash") or row.get("content_hash")
        path = row.get("path")
        if path and digest:
            parent_hash_by_path[path] = digest
    if not parent_hash_by_path:
        return []
    gc_paths: list[str] = []
    for row in intel_repo.list_file_provenance(overlay_project_id):
        path = row.get("path")
        overlay_hash = row.get("local_hash") or row.get("content_hash") or row.get("remote_hash")
        if path and overlay_hash and parent_hash_by_path.get(path) == overlay_hash:
            gc_paths.append(path)
    return gc_paths


async def gc_merged_overlay_files(project_id: UUID) -> None:
    from app.intelligence.services import IngestService
    from app.repositories.project_overlays_repository import ProjectOverlaysRepository

    intel_repo = get_intelligence_repository()
    ingest = IngestService(intel_repo)
    async with async_session_factory() as session:
        overlays = await ProjectOverlaysRepository(session).list_for_parent(project_id)
        for ov in overlays:
            gc_paths = collect_matching_overlay_paths(
                intel_repo, str(project_id), str(ov.overlay_project_id)
            )
            if not gc_paths:
                continue
            symbol_ids = intel_repo.tombstone_paths(str(ov.overlay_project_id), gc_paths)
            await ingest.delete_vectors_for_paths(
                project_id=ov.overlay_project_id,
                deleted_paths=gc_paths,
                deleted_symbol_ids=symbol_ids,
            )
            await ProjectOverlaysRepository(session).decrement_ahead(ov.id, len(gc_paths))
            logger.info(
                "github.overlay_gc",
                parent_project_id=str(project_id),
                overlay_project_id=str(ov.overlay_project_id),
                paths=len(gc_paths),
            )
        await session.commit()


async def run_github_index(
    project_id: UUID,
    user_id: UUID,
    repo_full_name: str,
    branch: str,
    *,
    force: bool = False,
    job_id: UUID | None = None,
    expected_sha: str | None = None,
) -> str:
    """Clone/pull + structural index. Returns outcome: completed|skipped|cancelled|failed."""
    logger.info(
        "github.index_started",
        project_id=str(project_id),
        repo=repo_full_name,
        branch=branch,
        force=force,
    )

    if not await _wait_for_project(project_id):
        message = "Project was not visible in the database before indexing could start"
        logger.error("github.index_project_missing", project_id=str(project_id))
        await _mark_index_failed(project_id, message)
        if job_id is not None:
            await mark_job_failed(job_id, message)
        return "failed"
    if await _is_cancelled(project_id):
        if job_id is not None:
            await mark_job_skipped(job_id, "Project indexing cancelled")
        return "cancelled"

    try:
        async with async_session_factory() as session:
            projects = ProjectRepository(session)
            oauth = OAuthConnectionRepository(session)
            github = GitHubService(oauth)
            project = await projects.get_by_id(project_id)
            if project is None:
                raise RuntimeError("Project disappeared before clone could start")
            if project.index_status == IndexStatus.CANCELLED.value:
                if job_id is not None:
                    await mark_job_skipped(job_id, "Project indexing cancelled")
                return "cancelled"

            remote_sha = expected_sha or await github.resolve_remote_head(
                user_id=user_id,
                repo_full_name=repo_full_name,
                branch=branch,
                project=project,
            )
            prior_sha = project.remote_head_sha
            has_index = int(project.symbol_count or 0) > 0 or int(project.file_count or 0) > 0
            if (
                not force
                and remote_sha
                and prior_sha
                and prior_sha == remote_sha
                and has_index
            ):
                project.last_synced_at = datetime.now(UTC)
                project.index_error = None
                await session.commit()
                logger.info(
                    "github.index_skipped_unchanged",
                    project_id=str(project_id),
                    sha=remote_sha,
                )
                if job_id is not None:
                    await mark_job_skipped(job_id, f"HEAD unchanged at {remote_sha}")
                try:
                    await gc_merged_overlay_files(project_id)
                except Exception as exc:
                    logger.warning(
                        "github.overlay_gc_failed",
                        project_id=str(project_id),
                        error=str(exc),
                    )
                return "skipped"

            clone_root, head_sha = await github.clone_or_pull(
                user_id=user_id,
                project_id=project_id,
                repo_full_name=repo_full_name,
                branch=branch,
                project=project,
            )
            project.root_path = str(clone_root)
            project.index_status = IndexStatus.INDEXING_STRUCTURAL.value
            project.index_error = None
            await session.commit()

        intel_repo = get_intelligence_repository()
        provenance = intel_repo.list_file_provenance(str(project_id))
        skip_paths = {
            row["path"]
            for row in provenance
            if row.get("local_hash")
            and (not row.get("remote_hash") or row["local_hash"] != row["remote_hash"])
        }

        changed_paths: set[str] | None = None
        deleted_paths: list[str] = []
        renames: list[dict[str, str]] = []
        if prior_sha and head_sha and not force and prior_sha != head_sha:
            changed_paths, deleted_paths, renames = await github.diff_paths(
                repo_path=clone_root, base_sha=prior_sha, head_sha=head_sha
            )
            if skip_paths and changed_paths is not None:
                changed_paths = {p for p in changed_paths if p not in skip_paths}
                deleted_paths = [p for p in deleted_paths if p not in skip_paths]
                renames = [
                    r
                    for r in renames
                    if r["from_path"] not in skip_paths and r["to_path"] not in skip_paths
                ]
        parsed_files = list(changed_paths) if changed_paths is not None else None

        payload = await asyncio.to_thread(
            ScanService().build_index_payload,
            project_id=project_id,
            root_path=str(clone_root),
            parsed_files=parsed_files,
            provenance="remote",
            skip_paths=skip_paths,
        )
        if await _is_cancelled(project_id):
            if job_id is not None:
                await mark_job_skipped(job_id, "Project indexing cancelled")
            return "cancelled"
        if parsed_files is not None and not payload["files"] and not deleted_paths and not renames:
            async with async_session_factory() as update_session:
                upd = ProjectRepository(update_session)
                row = await upd.get_by_id(project_id)
                if row is not None:
                    row.remote_head_sha = head_sha
                    row.last_synced_at = datetime.now(UTC)
                    row.index_error = None
                    await update_session.commit()
            logger.info(
                "github.index_skipped_no_changes",
                project_id=str(project_id),
                sha=head_sha,
            )
            if job_id is not None:
                await mark_job_skipped(job_id, f"No file changes at {head_sha}")
            try:
                await gc_merged_overlay_files(project_id)
            except Exception as exc:
                logger.warning(
                    "github.overlay_gc_failed",
                    project_id=str(project_id),
                    error=str(exc),
                )
            return "skipped"
        index_generation, batch_seq = intel_repo.allocate_next_index(
            str(project_id), source_stream="github"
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
            deleted_paths=deleted_paths,
            deleted_symbol_ids=[],
            renames=renames,
            files=payload["files"],
            symbols=payload["symbols"],
            edges=payload["edges"],
            source_stream="github",
            file_sources=payload.get("file_sources"),
            precise_symbols=payload.get("precise_symbols"),
            precise_occurrences=payload.get("precise_occurrences"),
            replace_snapshot=parsed_files is None,
            on_progress=progress_reporter,
        )
        if ingest.last_retired_symbol_ids:
            await ingest._delete_vectors(ingest.last_retired_symbol_ids)

        try:
            from app.intelligence.idf_stats import refresh_project_idf

            refresh_project_idf(intel_repo, str(project_id))
        except Exception as exc:
            logger.warning("github.idf_refresh_failed", project_id=str(project_id), error=str(exc))

        async with async_session_factory() as update_session:
            upd = ProjectRepository(update_session)
            row = await upd.get_by_id(project_id)
            if row is None:
                raise RuntimeError("Project disappeared after structural indexing")
            row.merkle_root = payload["merkle_root"]
            row.remote_head_sha = head_sha
            row.index_generation = index_generation
            row.file_count = file_count
            row.symbol_count = symbol_count
            row.index_status = IndexStatus.INDEXING_STRUCTURAL.value
            row.last_synced_at = datetime.now(UTC)
            await update_session.commit()

        await schedule_project_enrichment(
            project_id, index_generation=index_generation, batch_seq=batch_seq
        )

        from app.intelligence.reconcile import IndexReconcileService

        IndexReconcileService(get_intelligence_repository()).reconcile(project_id)

        async with async_session_factory() as feedback_session:
            from app.work.github_feedback import GitHubWorkFeedbackScanner

            scanner = GitHubWorkFeedbackScanner(
                feedback_session,
                github=GitHubService(OAuthConnectionRepository(feedback_session)),
                projects=ProjectRepository(feedback_session),
            )
            await scanner.scan_project(project_id, user_id)
            await feedback_session.commit()

        logger.info(
            "github.index_completed",
            project_id=str(project_id),
            file_count=file_count,
            symbol_count=symbol_count,
        )
        try:
            await gc_merged_overlay_files(project_id)
        except Exception as exc:
            logger.warning(
                "github.overlay_gc_failed",
                project_id=str(project_id),
                error=str(exc),
            )
        return "completed"
    except Exception as exc:
        logger.exception("github.index_failed", project_id=str(project_id))
        await _mark_index_failed(project_id, str(exc))
        if job_id is not None:
            await mark_job_failed(job_id, str(exc))
        return "failed"


async def schedule_github_index(
    project_id: UUID,
    user_id: UUID,
    repo_full_name: str,
    branch: str,
    *,
    force: bool = False,
    target_sha: str | None = None,
) -> None:
    """Enqueue GitHub indexing on the scan worker (durable Redis job)."""
    if _indexing_disabled():
        return
    await enqueue_github_index(
        project_id=project_id,
        user_id=user_id,
        repo_full_name=repo_full_name,
        branch=branch,
        force=force,
        target_sha=target_sha,
    )


def spawn_github_index(
    project_id: UUID,
    user_id: UUID,
    repo_full_name: str,
    branch: str,
    *,
    force: bool = False,
    target_sha: str | None = None,
) -> None:
    """Non-blocking enqueue from an already-running event loop (e.g. service layer)."""
    if _indexing_disabled():
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        logger.error(
            "github.index_spawn_no_loop",
            project_id=str(project_id),
            repo=repo_full_name,
        )
        return
    task = loop.create_task(
        enqueue_github_index(
            project_id=project_id,
            user_id=user_id,
            repo_full_name=repo_full_name,
            branch=branch,
            force=force,
            target_sha=target_sha,
        ),
        name=f"github-index-enqueue:{project_id}",
    )
    _track_task(task)
