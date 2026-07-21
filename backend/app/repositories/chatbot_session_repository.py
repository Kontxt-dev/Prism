from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.chatbot_session import ChatbotSession
from app.repositories.base import UserScopedRepository


class ChatbotSessionRepository(UserScopedRepository[ChatbotSession]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, ChatbotSession)

    async def get_open_by_id_for_user(
        self, session_id: UUID, user_id: UUID
    ) -> ChatbotSession | None:
        stmt = select(ChatbotSession).where(
            ChatbotSession.id == session_id,
            ChatbotSession.user_id == user_id,
            ChatbotSession.status == "open",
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
    ) -> list[ChatbotSession]:
        stmt = select(ChatbotSession).where(ChatbotSession.user_id == user_id)
        if status is not None:
            stmt = stmt.where(ChatbotSession.status == status)
        stmt = (
            stmt.order_by(ChatbotSession.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    def _search_filters(
        self,
        user_id: UUID,
        *,
        status: str | None,
        provider: str | None,
        project_id: UUID | None,
        q: str | None,
    ) -> list:
        filters = [ChatbotSession.user_id == user_id]
        if status is not None:
            filters.append(ChatbotSession.status == status)
        if provider is not None:
            filters.append(ChatbotSession.provider == provider)
        if project_id is not None:
            filters.append(ChatbotSession.project_id == project_id)
        if q:
            pattern = f"%{q}%"
            filters.append(
                or_(
                    ChatbotSession.query_text.ilike(pattern),
                    ChatbotSession.response_summary.ilike(pattern),
                )
            )
        return filters

    async def search_for_user(
        self,
        user_id: UUID,
        *,
        status: str | None = None,
        provider: str | None = None,
        project_id: UUID | None = None,
        q: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> list[ChatbotSession]:
        filters = self._search_filters(
            user_id, status=status, provider=provider, project_id=project_id, q=q
        )
        stmt = (
            select(ChatbotSession)
            .where(*filters)
            .order_by(ChatbotSession.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def count_for_user(
        self,
        user_id: UUID,
        *,
        status: str | None = None,
        provider: str | None = None,
        project_id: UUID | None = None,
        q: str | None = None,
    ) -> int:
        filters = self._search_filters(
            user_id, status=status, provider=provider, project_id=project_id, q=q
        )
        stmt = select(func.count()).select_from(ChatbotSession).where(*filters)
        result = await self._session.execute(stmt)
        return int(result.scalar_one())
