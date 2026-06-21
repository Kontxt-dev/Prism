from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.pipeline import PromptRun
from app.repositories.base import UserScopedRepository


class PromptRunRepository(UserScopedRepository[PromptRun]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, PromptRun)

    async def create(self, *, user_id: UUID, task_id: UUID) -> PromptRun:
        run = PromptRun(user_id=user_id, task_id=task_id)
        return await self.add(run)
