"""In-process pack/query cache for control-plane compose (TTL, not durable)."""

from __future__ import annotations

import hashlib
import re
import time
from threading import Lock
from typing import Any

_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_LOCK = Lock()
_DEFAULT_TTL_SEC = 7 * 60
_MAX_ENTRIES = 256


def normalize_query(query: str) -> str:
    q = (query or "").strip().lower()
    q = re.sub(r"\s+", " ", q)
    return q


def query_fingerprint(query: str) -> str:
    return hashlib.sha256(normalize_query(query).encode("utf-8")).hexdigest()[:16]


def cache_key(
    *,
    project_id: str,
    query: str,
    retrieval_mode: str,
    contract_profile: str = "full",
    intent_kind: str | None = None,
    pack_hash: str | None = None,
) -> str:
    raw = (
        f"{project_id}|{normalize_query(query)}|{retrieval_mode}|{contract_profile}"
        f"|{intent_kind or ''}|{pack_hash or ''}"
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def get_cached(key: str) -> dict[str, Any] | None:
    now = time.monotonic()
    with _LOCK:
        item = _CACHE.get(key)
        if not item:
            return None
        expires, payload = item
        if expires < now:
            _CACHE.pop(key, None)
            return None
        return dict(payload)


def set_cached(key: str, payload: dict[str, Any], *, ttl_sec: float = _DEFAULT_TTL_SEC) -> None:
    with _LOCK:
        if len(_CACHE) >= _MAX_ENTRIES:
            # Drop oldest by expiry
            oldest = sorted(_CACHE.items(), key=lambda kv: kv[1][0])[:64]
            for k, _ in oldest:
                _CACHE.pop(k, None)
        _CACHE[key] = (time.monotonic() + ttl_sec, dict(payload))


def clear_cache() -> None:
    with _LOCK:
        _CACHE.clear()


def queries_similar(a: str, b: str, *, min_overlap: float = 0.55) -> bool:
    """Cheap token Jaccard for Claude skip-fetch / same-topic detection."""
    ta = set(normalize_query(a).split())
    tb = set(normalize_query(b).split())
    if not ta or not tb:
        return False
    if ta == tb:
        return True
    inter = len(ta & tb)
    union = len(ta | tb)
    return (inter / union) >= min_overlap if union else False
