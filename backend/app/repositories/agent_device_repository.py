from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.agent_device import AgentDevice
from app.repositories.base import BaseRepository


class AgentDeviceRepository(BaseRepository[AgentDevice]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, AgentDevice)

    async def get_by_token_prefix(self, prefix: str) -> AgentDevice | None:
        stmt = select(AgentDevice).where(AgentDevice.token_prefix == prefix, AgentDevice.is_active.is_(True))
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_for_user(self, user_id: UUID) -> list[AgentDevice]:
        stmt = (
            select(AgentDevice)
            .where(AgentDevice.user_id == user_id, AgentDevice.is_active.is_(True))
            .order_by(AgentDevice.created_at.desc())
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def get_active_by_hostname_for_user(self, user_id: UUID, hostname: str) -> AgentDevice | None:
        normalized = hostname.strip()
        if not normalized:
            return None
        stmt = select(AgentDevice).where(
            AgentDevice.user_id == user_id,
            AgentDevice.is_active.is_(True),
            AgentDevice.hostname == normalized,
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_id_for_user(self, device_id: UUID, user_id: UUID) -> AgentDevice | None:
        stmt = select(AgentDevice).where(
            AgentDevice.id == device_id,
            AgentDevice.user_id == user_id,
            AgentDevice.is_active.is_(True),
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()
