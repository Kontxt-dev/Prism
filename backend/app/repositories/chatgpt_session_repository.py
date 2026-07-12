from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.chatgpt_session import ChatGPTSession
from app.repositories.base import UserScopedRepository


class ChatGPTSessionRepository(UserScopedRepository[ChatGPTSession]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, ChatGPTSession)

    async def get_open_by_id_for_user(
        self, session_id: UUID, user_id: UUID
    ) -> ChatGPTSession | None:
        stmt = select(ChatGPTSession).where(
            ChatGPTSession.id == session_id,
            ChatGPTSession.user_id == user_id,
            ChatGPTSession.status == "open",
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_by_status_for_user(
        self,
        user_id: UUID,
        *,
        status: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> list[ChatGPTSession]:
        stmt = select(ChatGPTSession).where(ChatGPTSession.user_id == user_id)
        if status is not None:
            stmt = stmt.where(ChatGPTSession.status == status)
        stmt = (
            stmt.order_by(ChatGPTSession.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())
