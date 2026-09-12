from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.oauth_connection import OAuthConnection
from app.repositories.base import UserScopedRepository


class OAuthConnectionRepository(UserScopedRepository[OAuthConnection]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, OAuthConnection)

    async def get_by_provider(self, user_id: UUID, provider: str) -> OAuthConnection | None:
        stmt = select(OAuthConnection).where(
            OAuthConnection.user_id == user_id,
            OAuthConnection.provider == provider,
            OAuthConnection.is_active.is_(True),
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_any_by_provider(self, user_id: UUID, provider: str) -> OAuthConnection | None:
        stmt = select(OAuthConnection).where(
            OAuthConnection.user_id == user_id,
            OAuthConnection.provider == provider,
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_organization_and_provider(
        self, org_id: UUID, provider: str
    ) -> OAuthConnection | None:
        stmt = select(OAuthConnection).where(
            OAuthConnection.organization_id == org_id,
            OAuthConnection.provider == provider,
            OAuthConnection.is_active.is_(True),
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_any_by_organization_and_provider(
        self, org_id: UUID, provider: str
    ) -> OAuthConnection | None:
        stmt = select(OAuthConnection).where(
            OAuthConnection.organization_id == org_id,
            OAuthConnection.provider == provider,
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_for_user_or_org(self, user_id: UUID, provider: str) -> OAuthConnection | None:
        conn = await self.get_by_provider(user_id, provider)
        if conn is not None:
            return conn
        from app.repositories.project_repository import ProjectRepository

        org_id = await ProjectRepository(self._session).organization_id_for_user(user_id)
        if org_id is None:
            return None
        return await self.get_by_organization_and_provider(org_id, provider)

    async def attach_organization(self, connection: OAuthConnection, user_id: UUID) -> None:
        from app.repositories.project_repository import ProjectRepository

        org_id = await ProjectRepository(self._session).organization_id_for_user(user_id)
        if org_id is not None:
            connection.organization_id = org_id
        if connection.connected_by_user_id is None:
            connection.connected_by_user_id = user_id

    async def upsert_connection(self, connection: OAuthConnection) -> OAuthConnection:
        # The unique constraint is on (user_id, provider) regardless of
        # is_active, so a previously-disconnected row must be reactivated
        # in place rather than inserted again, or this violates that
        # constraint the moment a user reconnects after disconnecting.
        existing = await self.get_any_by_provider(connection.user_id, connection.provider)
        if existing is None and connection.organization_id is not None:
            existing = await self.get_any_by_organization_and_provider(
                connection.organization_id, connection.provider
            )
        if existing is not None:
            existing.access_token_enc = connection.access_token_enc
            existing.refresh_token_enc = connection.refresh_token_enc
            existing.scopes = connection.scopes
            existing.external_login = connection.external_login
            existing.external_user_id = connection.external_user_id
            existing.token_expires_at = connection.token_expires_at
            existing.provider_account_id = connection.provider_account_id
            if connection.organization_id is not None:
                existing.organization_id = connection.organization_id
            if connection.connected_by_user_id is not None:
                existing.connected_by_user_id = connection.connected_by_user_id
            existing.is_active = True
            await self._session.flush()
            return existing
        return await self.add(connection)

    async def deactivate(self, user_id: UUID, provider: str) -> None:
        row = await self.get_by_provider(user_id, provider)
        if row is None:
            row = await self.get_for_user_or_org(user_id, provider)
        if row is not None:
            row.is_active = False
            await self._session.flush()
