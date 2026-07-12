from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from uuid import UUID

from app.core.enums import IndexStatus
from app.core.logging import get_logger
from app.db.session import async_session_factory
from app.intelligence.dependencies import get_intelligence_repository
from app.intelligence.services import IngestService, ScanService
from app.repositories.oauth_connection_repository import OAuthConnectionRepository
from app.repositories.project_repository import ProjectRepository
from app.services.github_service import GitHubService

logger = get_logger(__name__)

_PROJECT_LOOKUP_ATTEMPTS = 12
_PROJECT_LOOKUP_DELAY_SEC = 0.25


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
        row.index_status = IndexStatus.FAILED.value
        row.index_error = error[:2000]
        await session.commit()


async def run_github_index(
    project_id: UUID,
    user_id: UUID,
    repo_full_name: str,
    branch: str,
) -> None:
    logger.info(
        "github.index_started",
        project_id=str(project_id),
        repo=repo_full_name,
        branch=branch,
    )

    if not await _wait_for_project(project_id):
        message = "Project was not visible in the database before indexing could start"
        logger.error("github.index_project_missing", project_id=str(project_id))
        await _mark_index_failed(project_id, message)
        return

    try:
        async with async_session_factory() as session:
            projects = ProjectRepository(session)
            oauth = OAuthConnectionRepository(session)
            github = GitHubService(oauth)
            project = await projects.get_by_id(project_id)
            if project is None:
                raise RuntimeError("Project disappeared before clone could start")

            clone_root, head_sha = await github.clone_or_pull(
                user_id=user_id,
                project_id=project_id,
                repo_full_name=repo_full_name,
                branch=branch,
            )
            project.root_path = str(clone_root)
            project.remote_head_sha = head_sha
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

        payload = ScanService().build_index_payload(
            project_id=project_id,
            root_path=str(clone_root),
            provenance="remote",
            skip_paths=skip_paths,
        )
        ingest = IngestService(intel_repo)
        file_count, symbol_count = await ingest.apply_batch(
            project_id=project_id,
            batch_seq=1,
            merkle_root=payload["merkle_root"],
            index_generation=1,
            status=IndexStatus.READY_STRUCTURAL.value,
            deleted_paths=[],
            deleted_symbol_ids=[],
            renames=[],
            files=payload["files"],
            symbols=payload["symbols"],
            edges=payload["edges"],
            vectors=[],
        )

        async with async_session_factory() as update_session:
            upd = ProjectRepository(update_session)
            row = await upd.get_by_id(project_id)
            if row is None:
                raise RuntimeError("Project disappeared after structural indexing")
            row.merkle_root = payload["merkle_root"]
            row.index_generation = 1
            row.file_count = file_count
            row.symbol_count = symbol_count
            row.index_status = IndexStatus.READY_STRUCTURAL.value
            row.last_synced_at = datetime.now(UTC)
            await update_session.commit()

        await ingest.apply_batch(
            project_id=project_id,
            batch_seq=2,
            merkle_root=payload["merkle_root"],
            index_generation=2,
            status=IndexStatus.READY_SEMANTIC.value,
            deleted_paths=[],
            deleted_symbol_ids=[],
            renames=[],
            files=[],
            symbols=payload["symbols"],
            edges=[],
            vectors=[],
        )

        async with async_session_factory() as final_session:
            fin = ProjectRepository(final_session)
            row = await fin.get_by_id(project_id)
            if row is None:
                raise RuntimeError("Project disappeared after semantic indexing")
            row.index_status = IndexStatus.READY_SEMANTIC.value
            row.index_generation = 2
            row.last_synced_at = datetime.now(UTC)
            await final_session.commit()

        from app.intelligence.reconcile import IndexReconcileService

        IndexReconcileService(get_intelligence_repository()).reconcile(project_id)
        logger.info(
            "github.index_completed",
            project_id=str(project_id),
            file_count=file_count,
            symbol_count=symbol_count,
        )
    except Exception as exc:
        logger.exception("github.index_failed", project_id=str(project_id))
        await _mark_index_failed(project_id, str(exc))


def schedule_github_index(
    project_id: UUID,
    user_id: UUID,
    repo_full_name: str,
    branch: str,
) -> None:
    import os

    if os.getenv("PRISM_DISABLE_BACKGROUND_SCAN") == "1":
        return
    asyncio.create_task(run_github_index(project_id, user_id, repo_full_name, branch))
