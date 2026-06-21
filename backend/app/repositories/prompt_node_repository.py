from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.pipeline import PromptNode
from app.repositories.base import BaseRepository


class PromptNodeRepository(BaseRepository[PromptNode]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, PromptNode)

    async def list_for_run(self, run_id: UUID) -> list[PromptNode]:
        stmt = (
            select(PromptNode)
            .where(PromptNode.run_id == run_id)
            .order_by(PromptNode.exec_order.asc().nulls_last(), PromptNode.created_at.asc())
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())
