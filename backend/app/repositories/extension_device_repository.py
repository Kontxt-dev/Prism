from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.extension_device import ExtensionDevice
from app.repositories.base import BaseRepository


class ExtensionDeviceRepository(BaseRepository[ExtensionDevice]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, ExtensionDevice)

    async def get_by_token_prefix(self, prefix: str) -> ExtensionDevice | None:
        stmt = select(ExtensionDevice).where(
            ExtensionDevice.token_prefix == prefix, ExtensionDevice.is_active.is_(True)
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_for_user(self, user_id: UUID) -> list[ExtensionDevice]:
        stmt = (
            select(ExtensionDevice)
            .where(ExtensionDevice.user_id == user_id, ExtensionDevice.is_active.is_(True))
            .order_by(ExtensionDevice.created_at.desc())
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def list_for_user_and_provider(self, user_id: UUID, provider: str) -> list[ExtensionDevice]:
        stmt = (
            select(ExtensionDevice)
            .where(
                ExtensionDevice.user_id == user_id,
                ExtensionDevice.provider == provider,
                ExtensionDevice.is_active.is_(True),
            )
            .order_by(ExtensionDevice.created_at.desc())
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def get_by_id_for_user(self, device_id: UUID, user_id: UUID) -> ExtensionDevice | None:
        stmt = select(ExtensionDevice).where(
            ExtensionDevice.id == device_id,
            ExtensionDevice.user_id == user_id,
            ExtensionDevice.is_active.is_(True),
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()
