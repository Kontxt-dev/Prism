from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime
from uuid import UUID

from app.core.enums import IndexStatus
from app.core.logging import get_logger
from app.db.session import async_session_factory
from app.intelligence.dependencies import get_intelligence_repository
from app.intelligence.services import IngestService, ScanService
from app.repositories.project_repository import ProjectRepository

logger = get_logger(__name__)


async def run_initial_scan(project_id: UUID, root_path: str) -> None:
    async with async_session_factory() as session:
        projects = ProjectRepository(session)
        try:
            payload = ScanService().build_index_payload(project_id=project_id, root_path=root_path)
            ingest = IngestService(get_intelligence_repository())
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

            project = await projects.get_by_id(project_id)
            if project is None:
                return

            project.merkle_root = payload["merkle_root"]
            project.index_generation = 1
            project.file_count = file_count
            project.symbol_count = symbol_count
            project.index_status = IndexStatus.READY_STRUCTURAL.value
            project.index_error = None
            project.last_synced_at = datetime.now(UTC)
            await session.commit()

            await _run_semantic_pass(project_id, payload, file_count, symbol_count)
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


async def _run_semantic_pass(
    project_id: UUID,
    payload: dict,
    file_count: int,
    symbol_count: int,
) -> None:
    async with async_session_factory() as session:
        projects = ProjectRepository(session)
        project = await projects.get_by_id(project_id)
        if project is None:
            return
        project.index_status = IndexStatus.INDEXING_SEMANTIC.value
        await session.commit()

    ingest = IngestService(get_intelligence_repository())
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

    async with async_session_factory() as session:
        projects = ProjectRepository(session)
        project = await projects.get_by_id(project_id)
        if project is None:
            return
        project.index_status = IndexStatus.READY_SEMANTIC.value
        project.index_generation = 2
        project.file_count = file_count
        project.symbol_count = symbol_count
        project.last_synced_at = datetime.now(UTC)
        await session.commit()


def schedule_initial_scan(project_id: UUID, root_path: str) -> None:
    if os.getenv("PRISM_DISABLE_BACKGROUND_SCAN") == "1":
        return
    asyncio.create_task(run_initial_scan(project_id, root_path))
