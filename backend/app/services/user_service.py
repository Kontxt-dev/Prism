from uuid import UUID

from app.core.exceptions import ConflictError, NotFoundError, UnauthorizedError
from app.core.logging import bind_context, get_logger
from app.core.security import (
    extract_stored_prefix,
    generate_api_key,
    hash_api_key,
    hash_password,
    verify_api_key,
    verify_password,
)
from app.db.models.user import User
from app.repositories.user_repository import UserRepository

logger = get_logger(__name__)


class UserService:
    def __init__(self, user_repository: UserRepository) -> None:
        self._users = user_repository

    async def register_account(
        self,
        *,
        email: str,
        password: str,
        full_name: str,
        company: str | None,
        job_title: str | None,
        terms_version: str,
    ) -> User:
        normalized_email = email.strip().lower()
        normalized_name = full_name.strip()

        existing = await self._users.get_by_email(normalized_email)
        if existing is not None:
            raise ConflictError(f"An account with email {normalized_email} already exists")

        user = await self._users.create_account(
            email=normalized_email,
            password_hash=hash_password(password),
            full_name=normalized_name,
            company=company.strip() if company else None,
            job_title=job_title.strip() if job_title else None,
            terms_version=terms_version,
        )

        bind_context(user_id=str(user.id))
        logger.info("user.registered", email=user.email)

        return user

    async def login(self, *, email: str, password: str) -> User:
        normalized_email = email.strip().lower()
        user = await self._users.get_by_email(normalized_email)

        if user is None or user.password_hash is None:
            raise UnauthorizedError("Invalid email or password")

        if not verify_password(password, user.password_hash):
            raise UnauthorizedError("Invalid email or password")

        if not user.is_active:
            raise UnauthorizedError("Account is inactive")

        bind_context(user_id=str(user.id))
        logger.info("user.logged_in", email=user.email)

        return user

    async def get_by_id(self, user_id: str) -> User | None:
        return await self._users.get_by_id(UUID(user_id))

    async def get_by_id_for_user(self, user_id: str, owner_id: UUID) -> User | None:
        user = await self._users.get_by_id(UUID(user_id))
        if user is None or user.id != owner_id:
            return None
        return user

    async def issue_api_key(self, user_id: str) -> tuple[User, str]:
        user = await self._users.get_by_id(UUID(user_id))
        if user is None:
            raise NotFoundError("User", user_id)
        if user.api_key_hash is not None:
            raise ConflictError("An API key has already been issued for this user")

        api_key = generate_api_key()
        prefix = extract_stored_prefix(api_key)
        key_hash = hash_api_key(api_key)
        user = await self._users.set_api_key(
            user.id,
            api_key_hash=key_hash,
            api_key_prefix=prefix,
        )

        bind_context(user_id=str(user.id))
        logger.info("user.api_key_issued", api_key_prefix=prefix)

        return user, api_key

    async def authenticate_by_api_key(self, api_key: str) -> User | None:
        prefix = extract_stored_prefix(api_key)
        user = await self._users.get_by_api_key_prefix(prefix)
        if user is None or user.api_key_hash is None:
            return None
        if not verify_api_key(api_key, user.api_key_hash):
            return None
        return user
