from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.pipeline import Feedback
from app.repositories.base import BaseRepository


class FeedbackRepository(BaseRepository[Feedback]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, Feedback)

    async def list_recent_for_user(self, user_id: UUID, *, limit: int = 10) -> list[Feedback]:
        stmt = (
            select(Feedback)
            .where(Feedback.user_id == user_id)
            .order_by(Feedback.created_at.desc())
            .limit(limit)
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def create(
        self,
        *,
        user_id: UUID,
        run_id: UUID,
        node_id: UUID | None = None,
        user_rating: int | None = None,
        user_edit: str | None = None,
        was_accepted: bool | None = None,
    ) -> Feedback:
        feedback = Feedback(
            user_id=user_id,
            run_id=run_id,
            node_id=node_id,
            user_rating=user_rating,
            user_edit=user_edit,
            was_accepted=was_accepted,
        )
        return await self.add(feedback)
