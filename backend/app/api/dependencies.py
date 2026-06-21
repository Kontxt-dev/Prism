from collections.abc import AsyncGenerator

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ForbiddenError, UnauthorizedError
from app.core.logging import bind_context
from app.db.models.user import User
from app.db.session import get_db_session
from app.repositories.user_repository import UserRepository
from app.services.rate_limit_service import RateLimitService, get_rate_limit_policy, get_rate_limit_service
from app.services.user_service import UserService

_bearer_scheme = HTTPBearer(auto_error=False)


async def enforce_register_rate_limit(
    request: Request,
    rate_limiter: RateLimitService = Depends(get_rate_limit_service),
) -> None:
    await rate_limiter.enforce(request, get_rate_limit_policy("register"))


async def enforce_auth_read_rate_limit(
    request: Request,
    rate_limiter: RateLimitService = Depends(get_rate_limit_service),
) -> None:
    await rate_limiter.enforce(request, get_rate_limit_policy("auth_read"))


async def enforce_auth_write_rate_limit(
    request: Request,
    rate_limiter: RateLimitService = Depends(get_rate_limit_service),
) -> None:
    await rate_limiter.enforce(request, get_rate_limit_policy("auth_write"))


async def enforce_task_create_rate_limit(
    request: Request,
    rate_limiter: RateLimitService = Depends(get_rate_limit_service),
) -> None:
    await rate_limiter.enforce(request, get_rate_limit_policy("task_create"))


async def enforce_llm_rate_limit(
    request: Request,
    rate_limiter: RateLimitService = Depends(get_rate_limit_service),
) -> None:
    await rate_limiter.enforce(request, get_rate_limit_policy("llm_heavy"))


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async for session in get_db_session():
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


def get_user_repository(session: AsyncSession = Depends(get_db)) -> UserRepository:
    return UserRepository(session)


def get_user_service(
    user_repository: UserRepository = Depends(get_user_repository),
) -> UserService:
    return UserService(user_repository)


async def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    user_service: UserService = Depends(get_user_service),
) -> User:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise UnauthorizedError()

    user = await user_service.authenticate_by_api_key(credentials.credentials)
    if user is None:
        raise UnauthorizedError()

    if not user.is_active:
        raise ForbiddenError("Account is inactive")

    request.state.user = user
    request.state.user_id = str(user.id)
    bind_context(user_id=str(user.id))

    return user
