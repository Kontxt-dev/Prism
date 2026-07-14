from uuid import UUID

from sqlalchemy import func, or_, select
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

    def _search_filters(
        self,
        user_id: UUID,
        *,
        status: str | None,
        provider: str | None,
        project_id: UUID | None,
        q: str | None,
    ) -> list:
        filters = [ChatGPTSession.user_id == user_id]
        if status is not None:
            filters.append(ChatGPTSession.status == status)
        if provider is not None:
            filters.append(ChatGPTSession.provider == provider)
        if project_id is not None:
            filters.append(ChatGPTSession.project_id == project_id)
        if q:
            pattern = f"%{q}%"
            filters.append(
                or_(
                    ChatGPTSession.query_text.ilike(pattern),
                    ChatGPTSession.response_summary.ilike(pattern),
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
    ) -> list[ChatGPTSession]:
        filters = self._search_filters(
            user_id, status=status, provider=provider, project_id=project_id, q=q
        )
        stmt = (
            select(ChatGPTSession)
            .where(*filters)
            .order_by(ChatGPTSession.created_at.desc())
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
        stmt = select(func.count()).select_from(ChatGPTSession).where(*filters)
        result = await self._session.execute(stmt)
        return int(result.scalar_one())
