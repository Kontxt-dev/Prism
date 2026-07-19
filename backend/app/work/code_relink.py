from __future__ import annotations

import asyncio
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.db.session import async_session_factory
from app.repositories.work_repository import WorkEntityRepository
from app.work.linker.orchestrator import LinkerOrchestrator

logger = get_logger(__name__)

_relink_tasks: set[UUID] = set()


class WorkCodeRelinkService:
    """Re-run work→code linker after codebase index changes."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._entities = WorkEntityRepository(session)
        self._linker = LinkerOrchestrator(session)

    async def relink_project(self, project_id: UUID, *, limit: int = 200) -> int:
        items = await self._entities.list_for_project(
            project_id, entity_type="work_item", limit=limit
        )
        relinked = 0
        for entity in items:
            await self._linker.link_entity(entity)
            relinked += 1
        logger.info("work.relink.completed", project_id=str(project_id), count=relinked)
        return relinked


async def schedule_work_relink(project_id: UUID) -> None:
    if project_id in _relink_tasks:
        return
    _relink_tasks.add(project_id)
    try:
        async with async_session_factory() as session:
            service = WorkCodeRelinkService(session)
            await service.relink_project(project_id)
            await session.commit()
    except Exception as exc:
        logger.warning("work.relink.failed", project_id=str(project_id), error=str(exc))
    finally:
        _relink_tasks.discard(project_id)


def trigger_work_relink_background(project_id: UUID) -> None:
    asyncio.create_task(schedule_work_relink(project_id))
