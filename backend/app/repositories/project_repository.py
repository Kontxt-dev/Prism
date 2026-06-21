from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.project import Project
from app.repositories.base import UserScopedRepository


class ProjectRepository(UserScopedRepository[Project]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, Project)

    async def create(
        self,
        *,
        user_id: UUID,
        name: str,
        root_path: str,
    ) -> Project:
        project = Project(user_id=user_id, name=name, root_path=root_path)
        return await self.add(project)
