"""Honest Splunk saved-search handling — never execute tokenized SPL as-is."""

from __future__ import annotations

import re
from typing import Any

# Splunk dashboard / saved-search tokens: $token$, $token.field$, $env:FOO$
_TOKEN_RE = re.compile(r"\$[A-Za-z_][\w.:]*\$")
# Macros like `my_macro(args)` — also not safe to oneshot blindly.
_MACRO_RE = re.compile(r"`[^`]+`")


def annotate_saved_search(item: dict[str, Any]) -> dict[str, Any]:
    """Attach honest executability flags for catalog + routing."""
    out = dict(item)
    search = str(out.get("search") or "")
    tokens = _TOKEN_RE.findall(search)
    macros = _MACRO_RE.findall(search)
    out["tokens"] = tokens[:20]
    out["has_tokens"] = bool(tokens)
    out["has_macros"] = bool(macros)
    # Safe to seed terms only when the body is a plain search fragment.
    out["term_seed_ok"] = bool(search.strip()) and not tokens and not macros
    out["executable_oneshot"] = False  # we never run saved SPL verbatim
    return out


def term_seed_from_saved_search(saved: dict[str, Any] | None) -> tuple[str | None, str | None]:
    """Extract a plain term seed from a saved search, or skip with reason.

    Returns (seed_or_None, skip_reason_or_None).
    """
    if not saved:
        return None, None
    annotated = annotate_saved_search(saved) if "term_seed_ok" not in saved else saved
    search = str(annotated.get("search") or "").strip()
    if not search:
        return None, "empty"
    if annotated.get("has_tokens"):
        return None, "tokens"
    if annotated.get("has_macros"):
        return None, "macros"
    # Strip leading "search " and index= clauses — EventResolver rebuilds those.
    body = re.sub(r"(?i)^\s*search\s+", "", search)
    body = re.sub(r'(?i)\bindex\s*=\s*"[^"]+"', "", body)
    body = re.sub(r"(?i)\bindex\s*=\s*\S+", "", body)
    body = re.sub(r"(?i)\bearliest\s*=\s*\S+", "", body)
    body = re.sub(r"(?i)\blatest\s*=\s*\S+", "", body)
    # Drop pipe commands — we only want the search predicate as terms.
    if "|" in body:
        body = body.split("|", 1)[0]
    body = re.sub(r"\s+", " ", body).strip(" ()")
    if not body or len(body) < 2:
        return None, "no_terms"
    if "index=" in body.lower():
        # Still has index= after strip — treat as opaque; don't inject.
        return None, "opaque_index"
    return body[:400], None
