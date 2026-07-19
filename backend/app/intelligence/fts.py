"""FTS5 query normalization for symbol and chunk search."""

from __future__ import annotations

import re


def normalize_fts_query(query: str) -> str:
    """
    Turn free-text into an FTS5 OR query over meaningful tokens.
    Preserves dotted/camel identifiers as single tokens when present.
    """
    stripped = query.strip()
    if not stripped:
        return ""

    dotted = re.findall(r"[A-Za-z_][\w.]*[A-Za-z_]", stripped)
    tokens = dotted or re.findall(r"[A-Za-z0-9_]+", stripped)
    tokens = [t for t in tokens if len(t) > 2][:12]
    if not tokens:
        return _quote_token(stripped)
    return " OR ".join(_quote_token(t) for t in tokens)


def normalize_fts_phrase(query: str) -> str | None:
    """Exact phrase query when the input looks like a code snippet / identifier."""
    stripped = query.strip()
    if not stripped or len(stripped) < 3:
        return None
    if (stripped.startswith('"') and stripped.endswith('"')) or (
        " " not in stripped and re.fullmatch(r"[A-Za-z_][\w.]*", stripped)
    ):
        inner = stripped.strip('"')
        return f'"{inner.replace(chr(34), chr(34)+chr(34))}"'
    return None


def _quote_token(token: str) -> str:
    cleaned = token.replace('"', '""')
    if re.search(r"[^A-Za-z0-9_]", cleaned):
        return f'"{cleaned}"'
    return cleaned
