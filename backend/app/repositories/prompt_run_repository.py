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

    async def attach_preference_snapshot(
        self,
        run_id: UUID,
        user_id: UUID,
        snapshot: dict,
    ) -> PromptRun | None:
        run = await self.get_by_id_for_user(run_id, user_id)
        if run is None:
            return None
        run.user_preferences_json = snapshot
        await self._session.flush()
        return run
