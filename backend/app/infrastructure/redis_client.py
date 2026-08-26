from redis.asyncio import Redis

from app.config import settings

_redis: Redis | None = None


async def init_redis() -> Redis:
    global _redis
    _redis = Redis.from_url(
        settings.redis_url,
        decode_responses=True,
        socket_connect_timeout=5,
        socket_timeout=settings.redis_socket_timeout_sec,
        health_check_interval=30,
        retry_on_timeout=True,
        max_connections=50,
    )
    return _redis


async def close_redis() -> None:
    global _redis
    if _redis is not None:
        await _redis.aclose()
        _redis = None


def get_redis() -> Redis:
    if _redis is None:
        msg = "Redis client is not initialized"
        raise RuntimeError(msg)
    return _redis
