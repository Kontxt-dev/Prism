from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.chat_conversation import ChatConversation
from app.db.models.chat_message import ChatMessage
from app.repositories.base import UserScopedRepository


class ChatConversationRepository(UserScopedRepository[ChatConversation]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, ChatConversation)

    async def list_for_user(
        self,
        user_id: UUID,
        *,
        project_id: UUID | None = None,
        mode: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[ChatConversation]:
        stmt = select(ChatConversation).where(ChatConversation.user_id == user_id)
        if project_id is not None:
            stmt = stmt.where(ChatConversation.project_id == project_id)
        if mode is not None:
            stmt = stmt.where(ChatConversation.mode == mode)
        stmt = stmt.order_by(ChatConversation.updated_at.desc()).limit(limit).offset(offset)
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def rename(
        self, conversation: ChatConversation, title: str
    ) -> ChatConversation:
        conversation.title = title[:200]
        await self._session.flush()
        return conversation

    async def touch(self, conversation: ChatConversation) -> None:
        """Bump updated_at so recently-active conversations sort first."""
        from datetime import UTC, datetime

        conversation.updated_at = datetime.now(UTC)
        await self._session.flush()

    async def update_canvas_content(
        self, conversation: ChatConversation, content: str
    ) -> ChatConversation:
        from datetime import UTC, datetime

        conversation.canvas_content = content
        conversation.updated_at = datetime.now(UTC)
        await self._session.flush()
        return conversation

    async def update_planning_state(
        self, conversation: ChatConversation, state: dict | None
    ) -> ChatConversation:
        from datetime import UTC, datetime

        conversation.planning_state = state
        conversation.updated_at = datetime.now(UTC)
        await self._session.flush()
        return conversation


class ChatMessageRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, message: ChatMessage) -> ChatMessage:
        self._session.add(message)
        await self._session.flush()
        return message

    async def list_for_conversation(self, conversation_id: UUID) -> list[ChatMessage]:
        stmt = (
            select(ChatMessage)
            .where(ChatMessage.conversation_id == conversation_id)
            .order_by(ChatMessage.created_at.asc())
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())
