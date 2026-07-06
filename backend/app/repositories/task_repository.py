from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.task import Task
from app.repositories.base import UserScopedRepository


class TaskRepository(UserScopedRepository[Task]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, Task)

    async def create(
        self,
        *,
        user_id: UUID,
        raw_input: str,
        project_id: UUID | None = None,
    ) -> Task:
        task = Task(user_id=user_id, raw_input=raw_input, project_id=project_id)
        return await self.add(task)

    async def list_recent_for_user(
        self,
        user_id: UUID,
        *,
        limit: int = 20,
    ) -> list[Task]:
        stmt = (
            select(Task)
            .where(Task.user_id == user_id)
            .order_by(Task.created_at.desc())
            .limit(limit)
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())
