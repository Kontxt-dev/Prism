from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import ProjectSource
from app.db.models.project import Project
from app.db.models.project_overlay import ProjectOverlay
from app.intelligence.dependencies import get_intelligence_repository
from app.repositories.base import BaseRepository


class ProjectOverlaysRepository(BaseRepository[ProjectOverlay]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, ProjectOverlay)

    async def get_for_user(
        self, user_id: UUID, parent_project_id: UUID
    ) -> ProjectOverlay | None:
        stmt = select(ProjectOverlay).where(
            ProjectOverlay.parent_project_id == parent_project_id,
            ProjectOverlay.user_id == user_id,
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_overlay_project(self, overlay_project_id: UUID) -> ProjectOverlay | None:
        stmt = select(ProjectOverlay).where(
            ProjectOverlay.overlay_project_id == overlay_project_id
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_for_parent(self, parent_project_id: UUID) -> list[ProjectOverlay]:
        stmt = select(ProjectOverlay).where(
            ProjectOverlay.parent_project_id == parent_project_id
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def find_or_create(
        self,
        *,
        user_id: UUID,
        parent_project_id: UUID,
        org_id: UUID | None,
        parent_name: str,
        parent_root: str,
    ) -> ProjectOverlay:
        existing = await self.get_for_user(user_id, parent_project_id)
        if existing is not None:
            return existing

        overlay_project = Project(
            user_id=user_id,
            name=f"overlay:{str(user_id)[:8]}",
            root_path=f"overlay:{parent_project_id}",
            source=ProjectSource.AGENT.value,
            organization_id=org_id,
            is_overlay=True,
            index_status="pending",
        )
        self._session.add(overlay_project)
        await self._session.flush()
        get_intelligence_repository().ensure_project(str(overlay_project.id))

        row = ProjectOverlay(
            parent_project_id=parent_project_id,
            user_id=user_id,
            overlay_project_id=overlay_project.id,
            status="idle",
            ahead_count=0,
        )
        return await self.add(row)

    async def update_status(
        self,
        overlay_id: UUID,
        *,
        status: str | None = None,
        ahead_count: int | None = None,
        merkle: str | None = None,
    ) -> None:
        row = await self.get_by_id(overlay_id)
        if row is None:
            return
        if status is not None:
            row.status = status
        if ahead_count is not None:
            row.ahead_count = ahead_count
        if merkle is not None:
            row.last_merkle = merkle
        await self._session.flush()

    async def decrement_ahead(self, overlay_id: UUID, n: int) -> None:
        row = await self.get_by_id(overlay_id)
        if row is None:
            return
        current = int(row.ahead_count or 0)
        row.ahead_count = max(0, current - n)
        await self._session.flush()
