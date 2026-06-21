from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.preference_audit import PreferenceAuditLog
from app.repositories.base import BaseRepository


class PreferenceAuditRepository(BaseRepository[PreferenceAuditLog]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, PreferenceAuditLog)

    async def create_entry(
        self,
        *,
        user_id: UUID,
        source: str,
        changed_fields: dict,
        project_id: UUID | None = None,
    ) -> PreferenceAuditLog:
        entry = PreferenceAuditLog(
            user_id=user_id,
            source=source,
            changed_fields=changed_fields,
            project_id=project_id,
        )
        return await self.add(entry)

    async def list_for_user(self, user_id: UUID, *, limit: int = 50) -> list[PreferenceAuditLog]:
        stmt = (
            select(PreferenceAuditLog)
            .where(PreferenceAuditLog.user_id == user_id)
            .order_by(PreferenceAuditLog.created_at.desc())
            .limit(limit)
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())
