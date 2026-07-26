"""Per-file SHA256 parse cache — skip unchanged files on re-index."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

# Bump when parser/chunk semantics change so stale caches are ignored.
PARSE_CACHE_VERSION = "v2-constants-residuals"


def file_content_hash(content: bytes) -> str:
    if b"\r" in content:
        content = content.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    return hashlib.sha256(content).hexdigest()


def cache_key(content_hash: str) -> str:
    return f"{PARSE_CACHE_VERSION}:{content_hash}"


def cache_dir(base: Path) -> Path:
    d = base / "parse-cache"
    d.mkdir(parents=True, exist_ok=True)
    return d


def load_cached(base: Path, content_hash: str) -> dict[str, Any] | None:
    entry = cache_dir(base) / f"{cache_key(content_hash)}.json"
    if not entry.exists():
        # Legacy unversioned entries are intentionally ignored after parser changes.
        return None
    try:
        payload = json.loads(entry.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None
    if isinstance(payload, dict) and payload.get("cache_version") != PARSE_CACHE_VERSION:
        return None
    return payload


def save_cached(base: Path, content_hash: str, result: dict[str, Any]) -> None:
    entry = cache_dir(base) / f"{cache_key(content_hash)}.json"
    payload = dict(result)
    payload["cache_version"] = PARSE_CACHE_VERSION
    entry.write_text(json.dumps(payload), encoding="utf-8")


def clear_project_cache(base: Path) -> None:
    d = cache_dir(base)
    for f in d.glob("*.json"):
        f.unlink(missing_ok=True)
