import time
from typing import Protocol

from redis.asyncio import Redis

from app.core.rate_limit import (
    SLIDING_WINDOW_COUNTER_LUA,
    RateLimitResult,
    current_window_keys,
    evaluate_sliding_window_counter,
)


class RateLimitBackend(Protocol):
    async def check(self, scope_key: str, *, limit: int, window_seconds: int) -> RateLimitResult: ...


class RedisRateLimitBackend:
    def __init__(self, redis: Redis) -> None:
        self._redis = redis
        self._script = self._redis.register_script(SLIDING_WINDOW_COUNTER_LUA)

    async def check(self, scope_key: str, *, limit: int, window_seconds: int) -> RateLimitResult:
        now = time.time()
        current_key, previous_key, _ = current_window_keys(scope_key, window_seconds, now)
        result = await self._script(
            keys=[current_key, previous_key],
            args=[now, window_seconds, limit],
        )
        allowed = bool(int(result[0]))
        return RateLimitResult(
            allowed=allowed,
            limit=int(result[1]),
            remaining=int(result[2]),
            reset_at=int(result[3]),
        )


class LazyRedisRateLimitBackend:
    def __init__(self) -> None:
        self._backend: RedisRateLimitBackend | None = None

    def _get_backend(self) -> RedisRateLimitBackend:
        if self._backend is None:
            from app.infrastructure.redis_client import get_redis

            self._backend = RedisRateLimitBackend(get_redis())
        return self._backend

    async def check(self, scope_key: str, *, limit: int, window_seconds: int) -> RateLimitResult:
        return await self._get_backend().check(
            scope_key,
            limit=limit,
            window_seconds=window_seconds,
        )


class MemoryRateLimitBackend:
    def __init__(self) -> None:
        self._counters: dict[str, int] = {}

    async def check(self, scope_key: str, *, limit: int, window_seconds: int) -> RateLimitResult:
        now = time.time()
        current_key, previous_key, reset_at = current_window_keys(scope_key, window_seconds, now)
        current_count = self._counters.get(current_key, 0)
        previous_count = self._counters.get(previous_key, 0)
        result = evaluate_sliding_window_counter(
            current_count=current_count,
            previous_count=previous_count,
            limit=limit,
            window_seconds=window_seconds,
            now=now,
        )
        if result.allowed:
            self._counters[current_key] = current_count + 1
        return RateLimitResult(
            allowed=result.allowed,
            limit=limit,
            remaining=result.remaining,
            reset_at=reset_at,
        )
