"""Shared stack-trace helpers for ES/Splunk normalizers and signature digests."""

from __future__ import annotations

import re
from typing import Any

STACK_PREVIEW_CHARS = 2000
STACK_BODY_CHARS = 2000

_FILE_FRAME_RE = re.compile(
    r"([\w./\\-]+\.(?:py|ts|tsx|js|jsx|go|rs|java|rb|php|cs|kt))\b",
    re.IGNORECASE,
)
# Python traceback block embedded in a log message / _raw.
_PY_TRACEBACK_RE = re.compile(
    r"(Traceback \(most recent call last\):[\s\S]{20,})",
    re.IGNORECASE,
)
# Common Node / Java-style "at path:line" frames.
_AT_FRAME_RE = re.compile(
    r"(?:^|\n)\s*at\s+.+\(([^)\s]+\.(?:js|ts|tsx|jsx|java|kt)[^)]*)\)",
    re.IGNORECASE,
)
_FILE_LINE_RE = re.compile(
    r'File\s+"([^"]+\.(?:py|rb))"\s*,\s*line\s+\d+',
    re.IGNORECASE,
)


def top_frame(stack: str | None) -> str:
    if not stack:
        return ""
    match = _FILE_FRAME_RE.search(stack)
    return match.group(1).replace("\\", "/") if match else ""


def extract_stack_from_text(text: str | None) -> str:
    """Pull a traceback/stack preview out of a free-form message when no stack field exists."""
    raw = (text or "").strip()
    if not raw:
        return ""
    py = _PY_TRACEBACK_RE.search(raw)
    if py:
        return py.group(1).strip()[:STACK_PREVIEW_CHARS]
    # Message that is mostly a stack (starts with File "..." / at ...).
    if raw.lower().startswith("traceback ") or _FILE_LINE_RE.search(raw):
        return raw[:STACK_PREVIEW_CHARS]
    if _AT_FRAME_RE.search(raw) and raw.count("\n") >= 1:
        # Keep from first "at " frame onward when multi-line.
        idx = raw.lower().find("\nat ")
        if idx < 0 and raw.lstrip().lower().startswith("at "):
            return raw[:STACK_PREVIEW_CHARS]
        if idx >= 0:
            return raw[idx + 1 :].strip()[:STACK_PREVIEW_CHARS]
    return ""


def resolve_stack(*, field_stack: str | None, message: str | None) -> str:
    """Prefer dedicated stack field; fall back to traceback embedded in the message."""
    field = (field_stack or "").strip()
    if field:
        return field[:STACK_PREVIEW_CHARS]
    return extract_stack_from_text(message)


def best_stack_preview(entities: list[Any]) -> str:
    """Pick the most useful stack in a signature cluster (not necessarily the newest)."""
    candidates: list[str] = []
    for entity in entities:
        meta = getattr(entity, "metadata_json", None) or {}
        stack = str(meta.get("stack_preview") or "").strip()
        if not stack:
            msg = str(meta.get("message") or getattr(entity, "title", "") or "")
            stack = extract_stack_from_text(msg)
        if stack:
            candidates.append(stack[:STACK_PREVIEW_CHARS])
    if not candidates:
        return ""
    # Prefer stacks that yield a code file, then longer previews.
    candidates.sort(key=lambda s: (1 if top_frame(s) else 0, len(s)), reverse=True)
    return candidates[0]
