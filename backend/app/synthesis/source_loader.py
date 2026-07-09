"""Source loader — read fresh file content at task time.

Never uses cached summaries. Always reads live bytes from:
  1. Disk (local index: root_path mount)
  2. project_files content cache (remote index: Bridge pushed content_b64)

Falls back gracefully — a missing file returns None, never raises.
"""
from __future__ import annotations

import pathlib
from uuid import UUID

from app.core.logging import get_logger

logger = get_logger(__name__)


async def load_file_content(
    path: str,
    root_path: str,
    *,
    project_id: UUID | str | None = None,
) -> bytes | None:
    """Read file bytes from disk or Redis content cache. path is relative to root_path."""
    norm = path.replace("\\", "/").lstrip("/")
    if project_id is not None:
        from app.sync.content_cache import get_cached_file_content
        cached = await get_cached_file_content(project_id, norm)
        if cached is not None:
            return cached
    try:
        full = pathlib.Path(root_path) / norm
        if not full.exists():
            return None
        if full.stat().st_size > 2 * 1024 * 1024:  # 2 MB hard cap
            logger.debug("source_loader.too_large", path=path)
            return None
        return full.read_bytes()
    except (OSError, PermissionError) as exc:
        logger.debug("source_loader.read_error", path=path, error=str(exc))
        return None


def extract_symbol_slice(
    content: bytes,
    line_start: int,
    line_end: int,
    context_lines: int = 15,
) -> str:
    """Return lines [line_start-context, line_end+context] from content.

    Lines are 1-indexed. Returns empty string if indices are out of range.
    """
    if not content:
        return ""
    lines = content.decode("utf-8", errors="ignore").splitlines()
    total = len(lines)
    if line_start < 1:
        line_start = 1
    start_idx = max(0, line_start - 1 - context_lines)
    end_idx = min(total, line_end + context_lines)
    selected = lines[start_idx:end_idx]
    return "\n".join(selected)


def estimate_tokens(text: str) -> int:
    """Rough token estimate: 1 token ≈ 4 chars for code."""
    return max(1, len(text) // 4)
