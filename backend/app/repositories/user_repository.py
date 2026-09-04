from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.user import User
from app.repositories.base import BaseRepository


class UserRepository(BaseRepository[User]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, User)

    async def get_by_email(self, email: str) -> User | None:
        stmt = select(User).where(User.email == email)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_api_key_prefix(self, prefix: str) -> User | None:
        stmt = select(User).where(User.api_key_prefix == prefix)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def create_account(
        self,
        *,
        email: str,
        password_hash: str,
        full_name: str,
        company: str | None,
        job_title: str | None,
        terms_version: str,
    ) -> User:
        user = User(
            email=email,
            password_hash=password_hash,
            full_name=full_name,
            first_name=(full_name or "").strip().split(None, 1)[0] or None,
            last_name=(
                (full_name or "").strip().split(None, 1)[1]
                if len((full_name or "").strip().split(None, 1)) > 1
                else None
            ),
            company=company,
            job_title=job_title,
            terms_accepted_at=datetime.now(UTC),
            terms_version=terms_version,
            is_active=True,
        )
        return await self.add(user)

    async def set_api_key(
        self,
        user_id: UUID,
        *,
        api_key_hash: str,
        api_key_prefix: str,
    ) -> User:
        user = await self.get_by_id(user_id)
        if user is None:
            msg = f"User not found: {user_id}"
            raise ValueError(msg)
        user.api_key_hash = api_key_hash
        user.api_key_prefix = api_key_prefix
        await self._session.flush()
        return user
