from collections.abc import AsyncGenerator

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

import jwt

from app.core.exceptions import ForbiddenError, UnauthorizedError
from app.core.logging import bind_context
from app.core.security import API_KEY_PREFIX, decode_access_token
from app.db.models.user import User
from app.db.session import get_db_session
from app.repositories.user_repository import UserRepository
from app.services.rate_limit_service import RateLimitService, get_rate_limit_policy, get_rate_limit_service
from app.services.session_service import SessionService, get_session_service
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


async def enforce_gpt_rate_limit(
    request: Request,
    rate_limiter: RateLimitService = Depends(get_rate_limit_service),
) -> None:
    await rate_limiter.enforce(request, get_rate_limit_policy("gpt_action"))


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


async def get_current_user_allow_pw_change(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    user_service: UserService = Depends(get_user_service),
    session_service: SessionService = Depends(get_session_service),
) -> User:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise UnauthorizedError()

    token = credentials.credentials
    user: User | None = None

    if token.startswith(API_KEY_PREFIX):
        user = await user_service.authenticate_by_api_key(token)
    else:
        try:
            payload = decode_access_token(token)
            session_id = payload.get("sid")
            if not session_id or await session_service.get_session(session_id) is None:
                raise UnauthorizedError("Session expired or invalid. Please sign in again.")
            user = await user_service.get_by_id(payload["sub"])
        except jwt.ExpiredSignatureError:
            raise UnauthorizedError("Session expired. Please sign in again.") from None
        except jwt.PyJWTError:
            raise UnauthorizedError() from None

    if user is None:
        raise UnauthorizedError()

    if not user.is_active:
        raise ForbiddenError("Account is inactive")

    request.state.user = user
    request.state.user_id = str(user.id)
    bind_context(user_id=str(user.id))

    return user


async def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    user_service: UserService = Depends(get_user_service),
    session_service: SessionService = Depends(get_session_service),
) -> User:
    user = await get_current_user_allow_pw_change(
        request, credentials, user_service, session_service
    )
    if user.must_change_password:
        path = request.url.path.rstrip("/")
        allowed = {
            "/api/v1/auth/change-password",
            "/api/v1/auth/logout",
            "/api/v1/auth/session",
            "/api/v1/users/me",
        }
        if path not in allowed:
            raise ForbiddenError("Password change required")
    return user


async def require_org_admin(
    current_user: User = Depends(get_current_user),
    user_service: UserService = Depends(get_user_service),
):
    return await user_service.require_team_admin(current_user.id)
