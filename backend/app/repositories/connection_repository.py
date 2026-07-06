import secrets
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.user_connection import UserConnection
from app.repositories.base import UserScopedRepository


class ConnectionRepository(UserScopedRepository[UserConnection]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, UserConnection)

    async def get_by_slug_for_user(self, user_id: UUID, connector_slug: str) -> UserConnection | None:
        stmt = select(UserConnection).where(
            UserConnection.user_id == user_id,
            UserConnection.connector_slug == connector_slug,
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_device_token(self, device_token: str) -> UserConnection | None:
        stmt = select(UserConnection).where(UserConnection.device_token == device_token)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def upsert_for_user(
        self,
        *,
        user_id: UUID,
        connector_slug: str,
        status: str,
        device_token: str | None = None,
        device_name: str | None = None,
        metadata_json: dict | None = None,
        error_message: str | None = None,
        connected_at=None,
        last_seen_at=None,
    ) -> UserConnection:
        existing = await self.get_by_slug_for_user(user_id, connector_slug)
        if existing is None:
            connection = UserConnection(
                user_id=user_id,
                connector_slug=connector_slug,
                status=status,
                device_token=device_token,
                device_name=device_name,
                metadata_json=metadata_json,
                error_message=error_message,
                connected_at=connected_at,
                last_seen_at=last_seen_at,
            )
            return await self.add(connection)

        existing.status = status
        if device_token is not None:
            existing.device_token = device_token
        if device_name is not None:
            existing.device_name = device_name
        if metadata_json is not None:
            existing.metadata_json = metadata_json
        existing.error_message = error_message
        if connected_at is not None:
            existing.connected_at = connected_at
        if last_seen_at is not None:
            existing.last_seen_at = last_seen_at

        await self._session.flush()
        return existing

    @staticmethod
    def generate_device_token() -> str:
        return f"prism_dev_{secrets.token_urlsafe(24)}"
