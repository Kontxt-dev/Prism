import time

from app.config import settings
from app.core.exceptions import RateLimitError
from app.core.logging import get_logger
from app.core.rate_limit import RateLimitPolicy, RateLimitResult, resolve_rate_limit_key
from app.infrastructure.rate_limiter import LazyRedisRateLimitBackend, MemoryRateLimitBackend, RateLimitBackend

logger = get_logger(__name__)

_policies: dict[str, RateLimitPolicy] = {}


class RateLimitService:
    def __init__(self, backend: RateLimitBackend, *, enabled: bool = True) -> None:
        self._backend = backend
        self._enabled = enabled

    async def enforce(self, request, policy: RateLimitPolicy) -> RateLimitResult:
        if not self._enabled:
            return RateLimitResult(
                allowed=True,
                limit=policy.max_requests,
                remaining=policy.max_requests,
                reset_at=0,
            )

        scope_key = f"{policy.name}:{resolve_rate_limit_key(request, policy.scope)}"
        result = await self._backend.check(
            scope_key,
            limit=policy.max_requests,
            window_seconds=policy.window_seconds,
        )

        if not result.allowed:
            logger.warning(
                "rate_limit.exceeded",
                policy=policy.name,
                scope=policy.scope,
                limit=result.limit,
            )
            retry_after = max(1, result.reset_at - int(time.time()))
            raise RateLimitError(retry_after=retry_after)
        request.state.rate_limit_remaining = result.remaining
        request.state.rate_limit_reset_at = result.reset_at
        return result


_rate_limit_service: RateLimitService | None = None


def init_rate_limit_service(*, testing: bool, enabled: bool) -> RateLimitService:
    global _rate_limit_service
    if testing:
        backend: RateLimitBackend = MemoryRateLimitBackend()
    else:
        backend = LazyRedisRateLimitBackend()
    _rate_limit_service = RateLimitService(backend, enabled=enabled)
    return _rate_limit_service


def get_rate_limit_service() -> RateLimitService:
    if _rate_limit_service is None:
        msg = "Rate limit service is not initialized"
        raise RuntimeError(msg)
    return _rate_limit_service


def build_rate_limit_policies() -> dict[str, RateLimitPolicy]:
    return {
        "register": RateLimitPolicy.register(
            max_requests=settings.rate_limit_register_max,
            window_seconds=settings.rate_limit_register_window_sec,
        ),
        "auth_read": RateLimitPolicy.auth_read(
            max_requests=settings.rate_limit_auth_read_max,
            window_seconds=settings.rate_limit_auth_read_window_sec,
        ),
        "auth_write": RateLimitPolicy.auth_write(
            max_requests=settings.rate_limit_auth_write_max,
            window_seconds=settings.rate_limit_auth_write_window_sec,
        ),
        "task_create": RateLimitPolicy.task_create(
            max_requests=settings.rate_limit_task_create_max,
            window_seconds=settings.rate_limit_task_create_window_sec,
        ),
        "llm_heavy": RateLimitPolicy.llm_heavy(
            max_requests=settings.rate_limit_llm_max,
            window_seconds=settings.rate_limit_llm_window_sec,
        ),
    }


def refresh_rate_limit_policies() -> None:
    global _policies
    _policies = build_rate_limit_policies()


def get_rate_limit_policy(name: str) -> RateLimitPolicy:
    if not _policies:
        refresh_rate_limit_policies()
    return _policies[name]