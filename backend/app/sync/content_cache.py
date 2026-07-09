"""Redis-backed file content cache for remote-indexed projects.

When the Bridge pushes file content during remote indexing, we cache bytes here
so synthesis can read Tier 1/2 content without a disk mount.
"""
from __future__ import annotations

import base64
from uuid import UUID

from app.core.logging import get_logger

logger = get_logger(__name__)

_CONTENT_TTL_SECONDS = 86_400  # 24 h
_MAX_BYTES = 512 * 1024        # 512 KB per file


def _key(project_id: UUID | str, path: str) -> str:
    norm = path.replace("\\", "/").lstrip("/")
    return f"prism:content:{project_id}:{norm}"


async def cache_file_content(project_id: UUID | str, path: str, content: bytes) -> None:
    if not content or len(content) > _MAX_BYTES:
        return
    try:
        from app.infrastructure.redis_client import get_redis
        redis = await get_redis()
        payload = base64.b64encode(content).decode("ascii")
        await redis.setex(_key(project_id, path), _CONTENT_TTL_SECONDS, payload)
    except Exception as exc:
        logger.debug("content_cache.write.error", path=path, error=str(exc))


async def get_cached_file_content(project_id: UUID | str, path: str) -> bytes | None:
    try:
        from app.infrastructure.redis_client import get_redis
        redis = await get_redis()
        raw = await redis.get(_key(project_id, path))
        if not raw:
            return None
        return base64.b64decode(raw)
    except Exception as exc:
        logger.debug("content_cache.read.error", path=path, error=str(exc))
        return None
