from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.project_preference import ProjectPreference
from app.repositories.base import BaseRepository


class ProjectPreferenceRepository(BaseRepository[ProjectPreference]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, ProjectPreference)

    async def get_by_project_id(self, project_id: UUID) -> ProjectPreference | None:
        stmt = select(ProjectPreference).where(ProjectPreference.project_id == project_id)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def upsert(self, preference: ProjectPreference) -> ProjectPreference:
        existing = await self.get_by_project_id(preference.project_id)
        if existing is None:
            return await self.add(preference)

        for field in (
            "output_style",
            "default_mode",
            "default_approval_mode",
            "change_budget_json",
            "constraints",
        ):
            setattr(existing, field, getattr(preference, field))

        await self._session.flush()
        return existing

    async def delete_for_project(self, project_id: UUID) -> None:
        existing = await self.get_by_project_id(project_id)
        if existing is not None:
            await self.delete(existing)
