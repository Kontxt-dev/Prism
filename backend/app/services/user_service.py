from app.core.exceptions import ConflictError
from app.core.logging import bind_context, get_logger
from app.db.models.user import User
from app.repositories.user_repository import UserRepository

logger = get_logger(__name__)


class UserService:
    def __init__(self, user_repository: UserRepository) -> None:
        self._users = user_repository

    async def register(self, email: str) -> User:
        normalized = email.strip().lower()

        existing = await self._users.get_by_email(normalized)
        if existing is not None:
            raise ConflictError(f"An account with email {normalized} already exists")

        user = await self._users.create(normalized)

        bind_context(user_id=str(user.id))
        logger.info("user.created", email=user.email)

        return user

    async def get_by_id(self, user_id: str) -> User | None:
        from uuid import UUID

        return await self._users.get_by_id(UUID(user_id))
