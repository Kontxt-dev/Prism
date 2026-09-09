from uuid import UUID

from app.db.models.project_device_link import ProjectDeviceLink
from app.repositories.base import BaseRepository
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession


class ProjectDeviceLinkRepository(BaseRepository[ProjectDeviceLink]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, ProjectDeviceLink)

    async def get_device_id(self, *, project_id: UUID, user_id: UUID) -> UUID | None:
        stmt = select(ProjectDeviceLink.device_id).where(
            ProjectDeviceLink.project_id == project_id,
            ProjectDeviceLink.user_id == user_id,
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def upsert(
        self, *, project_id: UUID, device_id: UUID, user_id: UUID
    ) -> tuple[ProjectDeviceLink, bool]:
        stmt = select(ProjectDeviceLink).where(
            ProjectDeviceLink.project_id == project_id,
            ProjectDeviceLink.user_id == user_id,
        )
        existing = (await self._session.execute(stmt)).scalar_one_or_none()
        if existing is not None:
            changed = existing.device_id != device_id
            existing.device_id = device_id
            await self._session.flush()
            return existing, changed
        link = ProjectDeviceLink(project_id=project_id, device_id=device_id, user_id=user_id)
        return await self.add(link), True
