"""Evidence-based query grounding: distinctive tokens must appear in code bodies.

Stop/drill decisions should not use hit counts, hub-file names, or intent regexes.
A query is grounded when its distinctive tokens appear in implementation bodies —
not in import strings, route tables, or barrel re-exports.
"""

from __future__ import annotations

import re
from typing import Any

from app.intelligence.query_literals import extract_query_literals

CODE_BODY_KINDS = frozenset(
    {
        "function",
        "method",
        "class",
        "constant",
        "module",
        "variable",
        "type",
        "interface",
    }
)
NON_BODY_KINDS = frozenset(
    {
        "import",
        "route",
        "barrel_export",
        "doc",
        "config",
    }
)

_IDENTITY_FIELDS = (
    "qualified_name",
    "name",
    "file_path",
    "path",
    "signature",
    "summary",
)
_BODY_FIELDS = ("chunk_text", "body_snippet", "code", "text", "preview")

# Auto-read of a hub file is kind=file_read and includes import lines in chunk_text.
# Those must not count as implementation evidence.
_IMPORT_LINE_RE = re.compile(
    r"^\s*(?:import\s|from\s+\S+\s+import|(?:const|let|var)\s+\w+\s*=\s*require\s*\(|"
    r"require\s*\(|export\s+\*\s+from|export\s+type\s+\{[^}]*\}\s+from|"
    r"export\s+\{[^}]*\}\s+from|using\s+[\w.]+;)",
    re.IGNORECASE,
)


def strip_import_lines(text: str) -> str:
    """Drop import/re-export/require lines so hub-file reads cannot fake grounding."""
    if not text:
        return ""
    return "\n".join(line for line in text.splitlines() if not _IMPORT_LINE_RE.match(line))

_CONTENT_WORD_RE = re.compile(r"[A-Za-z][A-Za-z0-9_-]{3,}")
_CONTENT_STOP = frozenset(
    {
        "about",
        "after",
        "also",
        "does",
        "from",
        "have",
        "into",
        "just",
        "like",
        "more",
        "most",
        "only",
        "over",
        "same",
        "some",
        "such",
        "than",
        "that",
        "them",
        "then",
        "this",
        "what",
        "when",
        "where",
        "which",
        "with",
        "work",
        "works",
        "working",
        "please",
        "using",
        "used",
        "your",
        "their",
        "there",
        "these",
        "those",
        "could",
        "would",
        "should",
        "how",
        "the",
        "and",
        "for",
        "not",
        "use",
        "can",
        "any",
        "all",
        "code",
        "file",
        "function",
        "class",
        "method",
        "explain",
        "trace",
        "show",
        "tell",
        "need",
        "want",
        "make",
        "doesn",
        "isn",
        "aren",
        "wasn",
        "were",
        "been",
        "being",
        "have",
        "has",
        "had",
        "will",
        "shall",
        "may",
        "might",
        "must",
        "here",
        "very",
        "really",
        "actually",
        "currently",
        "already",
        "still",
        "also",
        "just",
        "maybe",
        "something",
        "anything",
        "everything",
        "nothing",
        "because",
        "while",
        "before",
        "after",
        "between",
        "through",
        "without",
        "within",
        "across",
        "under",
        "above",
        "below",
        "during",
        "once",
        "again",
        "each",
        "every",
        "other",
        "another",
        "both",
        "either",
        "neither",
        "whether",
        "whose",
        "whom",
        "why",
        "who",
        "via",
        "per",
        "etc",
        "demo",
        "demos",
    }
)


def distinctive_tokens(query: str) -> list[str]:
    """CamelCase, snake_case, quoted strings, paths — plus content words when
    the query has no identifier-shaped literals.
    """
    pins = extract_query_literals(query).pin_terms(limit=12)
    if pins:
        return pins
    return _content_words(query)


def _content_words(query: str) -> list[str]:
    """Fallback tokens for English questions that name no identifier literals."""
    out: list[str] = []
    seen: set[str] = set()
    for word in _CONTENT_WORD_RE.findall(query or ""):
        key = word.lower()
        if key in _CONTENT_STOP or key in seen:
            continue
        seen.add(key)
        out.append(word)
        if len(out) >= 12:
            break
    return out


def subject_grounded(query: str, symbols: list[dict[str, Any]] | None) -> bool:
    """True when distinctive query tokens co-locate in at least one code body chunk.

    Per-chunk co-location: requires at least one body-kind chunk to satisfy
    (N - allowed_missing) of the distinctive tokens. This prevents scattered
    token hits across unrelated files from faking grounding.

    Falls back to full-text matching when no symbol has a chunk/kind label.
    Queries with no distinctive tokens are grounded only if any symbols exist.
    """
    tokens = distinctive_tokens(query)
    if not tokens:
        return bool(symbols)
    rows = list(symbols or [])
    has_any_kind = any(
        (s.get("chunk_kind") or s.get("kind") or "").strip() for s in rows
    )

    if not has_any_kind:
        fallback = _collect_all_text(rows)
        ungrounded = [t for t in tokens if t.lower() not in fallback]
        allowed_missing = 1 if len(tokens) >= 3 else 0
        return len(ungrounded) <= allowed_missing

    # Per-chunk co-location: at least one body chunk must satisfy
    # >= (N - allowed_missing) tokens.
    allowed_missing = 1 if len(tokens) >= 3 else 0
    token_lowers = [t.lower() for t in tokens]
    best_ungrounded = len(tokens)

    for s in rows:
        kind = (s.get("chunk_kind") or s.get("kind") or "").lower()
        if kind and kind in NON_BODY_KINDS:
            continue
        chunk = strip_import_lines(
            str(s.get("chunk_text") or s.get("body_snippet") or s.get("code") or "")
        ).lower()
        if not chunk:
            continue
        miss = sum(1 for tl in token_lowers if tl not in chunk)
        best_ungrounded = min(best_ungrounded, miss)
        if best_ungrounded <= allowed_missing:
            return True

    return best_ungrounded <= allowed_missing


def ungrounded_tokens(
    query: str, symbols: list[dict[str, Any]] | None
) -> list[str]:
    """Return tokens absent from every body-kind chunk (diagnostic use).

    A token is considered reachable if ANY body-kind chunk contains it.
    This is intentionally looser than subject_grounded's co-location check
    so callers can see which individual tokens are missing.
    """
    tokens = distinctive_tokens(query)
    if not tokens:
        return []
    rows = list(symbols or [])
    has_any_kind = any(
        (s.get("chunk_kind") or s.get("kind") or "").strip() for s in rows
    )
    if not has_any_kind:
        return [t for t in tokens if t.lower() not in _collect_all_text(rows)]
    reachable: set[str] = set()
    for s in rows:
        kind = (s.get("chunk_kind") or s.get("kind") or "").lower()
        if kind and kind in NON_BODY_KINDS:
            continue
        chunk = strip_import_lines(
            str(s.get("chunk_text") or s.get("body_snippet") or s.get("code") or "")
        ).lower()
        for t in tokens:
            if t.lower() in chunk:
                reachable.add(t.lower())
    return [t for t in tokens if t.lower() not in reachable]


def hit_text_blob(hit: dict[str, Any], *, include_kind: bool = False) -> str:
    """Text used for term matching, omitting bodies of import/route/barrel chunks."""
    kind = (hit.get("chunk_kind") or hit.get("kind") or "").lower()
    keys = list(_IDENTITY_FIELDS)
    if include_kind:
        keys.append("kind")
    identity = " ".join(str(hit.get(k) or "") for k in keys)
    if kind in NON_BODY_KINDS:
        return identity
    body = strip_import_lines(" ".join(str(hit.get(k) or "") for k in _BODY_FIELDS))
    return f"{identity} {body}".strip()


def grounding_score(hit: dict[str, Any], tokens: list[str]) -> int:
    """How many distinctive tokens appear in this hit's implementation text.

    Applies a thin-delegation penalty: pure forwarding wrappers (≤ 3 non-trivial
    body lines) score one less than a real implementation of the same token count,
    so _auto_read_top_spans reads actual implementations first.
    """
    if not tokens:
        return 0
    blob = hit_text_blob(hit).lower()
    base = sum(1 for t in tokens if t and t.lower() in blob)
    if base > 0:
        body = strip_import_lines(
            str(hit.get("chunk_text") or hit.get("body_snippet") or hit.get("code") or "")
        )
        non_trivial = [
            ln
            for ln in body.splitlines()
            if ln.strip() and not ln.strip().startswith(("#", "//", "/*", "*"))
        ]
        if len(non_trivial) <= 3:
            base = max(0, base - 1)  # thin delegation: sort lower than real impl
    return base


def _collect_body_text(symbols: list[dict[str, Any]]) -> str:
    parts: list[str] = []
    for s in symbols:
        kind = (s.get("chunk_kind") or s.get("kind") or "").lower()
        if kind and kind in NON_BODY_KINDS:
            continue
        parts.append(
            strip_import_lines(
                str(
                    s.get("chunk_text")
                    or s.get("body_snippet")
                    or s.get("code")
                    or ""
                )
            )
        )
    return "\n".join(parts).lower()


def _collect_all_text(symbols: list[dict[str, Any]]) -> str:
    parts: list[str] = []
    for s in symbols:
        for k in (
            "chunk_text",
            "body_snippet",
            "code",
            "summary",
            "signature",
            "file_path",
            "qualified_name",
        ):
            value = str(s.get(k) or "")
            if k in _BODY_FIELDS:
                value = strip_import_lines(value)
            parts.append(value)
    return "\n".join(parts).lower()
