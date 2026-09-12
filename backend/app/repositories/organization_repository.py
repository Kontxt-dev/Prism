from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.organization import Organization, OrganizationMembership
from app.db.models.user import User
from app.repositories.base import BaseRepository


class OrganizationRepository(BaseRepository[Organization]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, Organization)

    async def get_membership(
        self, user_id: UUID, organization_id: UUID
    ) -> OrganizationMembership | None:
        stmt = select(OrganizationMembership).where(
            OrganizationMembership.organization_id == organization_id,
            OrganizationMembership.user_id == user_id,
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_user_team(
        self, user_id: UUID
    ) -> tuple[Organization, OrganizationMembership] | None:
        stmt = (
            select(Organization, OrganizationMembership)
            .join(
                OrganizationMembership,
                OrganizationMembership.organization_id == Organization.id,
            )
            .where(OrganizationMembership.user_id == user_id)
            .order_by(Organization.created_at.asc())
            .limit(1)
        )
        result = await self._session.execute(stmt)
        row = result.first()
        if row is None:
            return None
        return row[0], row[1]

    async def list_members(
        self, organization_id: UUID
    ) -> list[tuple[User, OrganizationMembership]]:
        stmt = (
            select(User, OrganizationMembership)
            .join(OrganizationMembership, OrganizationMembership.user_id == User.id)
            .where(OrganizationMembership.organization_id == organization_id)
            .order_by(OrganizationMembership.role.asc(), User.created_at.asc())
        )
        result = await self._session.execute(stmt)
        return [(row[0], row[1]) for row in result.all()]

    async def count_owners(self, organization_id: UUID) -> int:
        stmt = select(func.count()).select_from(OrganizationMembership).where(
            OrganizationMembership.organization_id == organization_id,
            OrganizationMembership.role == "owner",
        )
        result = await self._session.execute(stmt)
        return int(result.scalar_one() or 0)

    async def add_membership(
        self, membership: OrganizationMembership
    ) -> OrganizationMembership:
        self._session.add(membership)
        await self._session.flush()
        return membership

    async def delete_membership(self, membership: OrganizationMembership) -> None:
        await self._session.delete(membership)
        await self._session.flush()
