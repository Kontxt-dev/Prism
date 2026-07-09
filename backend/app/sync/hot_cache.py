"""Hot context cache — Redis-backed activity signals per project.

Tracks:
    - active_files: files recently opened in Cursor (recency boost in retrieval)
    - recent_edits: files changed recently (stronger signal than just opened)
    - selection: last selection_shared from Bridge (highest-confidence anchor)
    - branch: current git branch

TTLs are short (5–15 min) — stale context is worse than no context.
All ops are fire-and-forget; Redis failure never raises to callers.
"""
from __future__ import annotations

import json
from datetime import UTC, datetime
from uuid import UUID

from app.core.logging import get_logger

logger = get_logger(__name__)

_MAX_ACTIVE_FILES = 10
_MAX_RECENT_EDITS = 20
_HOT_TTL_SECONDS = 900        # 15 min
_SELECTION_TTL_SECONDS = 300  # 5 min


def _key(project_id: UUID | str) -> str:
    return f"prism:hot:{project_id}"


def _sel_key(project_id: UUID | str) -> str:
    return f"prism:sel:{project_id}"


async def record_file_opened(project_id: UUID | str, path: str) -> None:
    """Call on FILE_OPENED bridge event."""
    try:
        from app.infrastructure.redis_client import get_redis
        redis = await get_redis()
        key = _key(project_id)
        raw = await redis.get(key)
        data: dict = json.loads(raw) if raw else {}
        active = data.get("active_files", [])
        if path in active:
            active.remove(path)
        active.insert(0, path)
        data["active_files"] = active[:_MAX_ACTIVE_FILES]
        await redis.setex(key, _HOT_TTL_SECONDS, json.dumps(data))
    except Exception as exc:
        logger.debug("hot_cache.record_opened.error", error=str(exc))


async def record_file_edited(project_id: UUID | str, path: str) -> None:
    """Call on FILE_CHANGED bridge event (after successful index_changed_file)."""
    try:
        from app.infrastructure.redis_client import get_redis
        redis = await get_redis()
        key = _key(project_id)
        raw = await redis.get(key)
        data: dict = json.loads(raw) if raw else {}

        # recent_edits: list of {path, at}
        edits: list[dict] = data.get("recent_edits", [])
        edits = [e for e in edits if e.get("path") != path]
        edits.insert(0, {"path": path, "at": datetime.now(UTC).isoformat()})
        data["recent_edits"] = edits[:_MAX_RECENT_EDITS]

        # Also push to active_files
        active = data.get("active_files", [])
        if path in active:
            active.remove(path)
        active.insert(0, path)
        data["active_files"] = active[:_MAX_ACTIVE_FILES]

        await redis.setex(key, _HOT_TTL_SECONDS, json.dumps(data))
    except Exception as exc:
        logger.debug("hot_cache.record_edited.error", error=str(exc))


async def record_selection(
    project_id: UUID | str,
    path: str,
    line_start: int,
    line_end: int,
    snippet: str,
) -> None:
    """Call on SELECTION_SHARED bridge event."""
    try:
        from app.infrastructure.redis_client import get_redis
        redis = await get_redis()
        payload = json.dumps({
            "path": path,
            "line_start": line_start,
            "line_end": line_end,
            "snippet": snippet[:500],
            "at": datetime.now(UTC).isoformat(),
        })
        await redis.setex(_sel_key(project_id), _SELECTION_TTL_SECONDS, payload)
    except Exception as exc:
        logger.debug("hot_cache.record_selection.error", error=str(exc))


async def record_branch(project_id: UUID | str, branch: str) -> None:
    try:
        from app.infrastructure.redis_client import get_redis
        redis = await get_redis()
        key = _key(project_id)
        raw = await redis.get(key)
        data: dict = json.loads(raw) if raw else {}
        data["branch"] = branch
        await redis.setex(key, _HOT_TTL_SECONDS, json.dumps(data))
    except Exception as exc:
        logger.debug("hot_cache.record_branch.error", error=str(exc))


async def get_hot_context(project_id: UUID | str) -> dict:
    """Return hot context dict for use in retrieval/packing.

    Keys: active_files, recent_edits, selection, branch.
    Never raises — returns empty dict on any failure.
    """
    try:
        from app.infrastructure.redis_client import get_redis
        redis = await get_redis()
        raw = await redis.get(_key(project_id))
        data: dict = json.loads(raw) if raw else {}

        sel_raw = await redis.get(_sel_key(project_id))
        if sel_raw:
            data["selection"] = json.loads(sel_raw)

        return data
    except Exception as exc:
        logger.debug("hot_cache.get.error", error=str(exc))
        return {}
