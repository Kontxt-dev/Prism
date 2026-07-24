"""Concept expansion for vague architecture / runtime queries."""

from __future__ import annotations

import re

# Conceptual terms → retrieval-friendly synonyms that appear in real code.
_CONCEPT_MAP: dict[str, tuple[str, ...]] = {
    "gating": ("gate", "enforce", "enforcement", "policy", "allow", "block", "authorize", "authorization"),
    "gate": ("gating", "enforce", "enforcement", "policy", "allow", "block", "authorize"),
    "auth": ("authentication", "authorization", "login", "session", "token", "jwt", "oauth"),
    "permission": ("authorize", "policy", "rbac", "acl", "allow", "deny"),
    "middleware": ("interceptor", "hook", "wrapper", "decorator", "pipeline"),
    "runtime": ("executor", "engine", "sdk", "client", "agent"),
    "policy": ("enforce", "enforcement", "rule", "allow", "block", "evaluate"),
    "block": ("blocked", "deny", "reject", "on_blocked", "forbid"),
    "allow": ("allowed", "permit", "authorize", "grant"),
    "approval": ("consent", "confirm", "escalate", "human"),
    "revocation": ("revoke", "revoked", "invalid", "jwks", "blacklist"),
    "metrics": ("prometheus", "histogram", "counter", "observe", "telemetry"),
    "secret": ("secrets", "credential", "api_key", "vault", "loader"),
    "layer": ("module", "component", "service", "runtime", "middleware"),
}

_TOKEN_RE = re.compile(r"[a-zA-Z_][a-zA-Z0-9_]{2,}")


def expand_query_concepts(query: str, *, max_extra_terms: int = 8) -> str:
    """Append synonym terms when the query uses conceptual vocabulary.

    Keeps the original query intact and adds a short bag of related tokens so
    sparse/dense channels can hit implementation modules (e.g. enforcement.py)
    even when the user said \"gating layer\".
    """
    q = (query or "").strip()
    if not q:
        return q
    lowered = q.lower()
    words = {t.lower() for t in _TOKEN_RE.findall(q)}
    extras: list[str] = []
    seen = set(words)
    for word in words:
        synonyms = _CONCEPT_MAP.get(word)
        if not synonyms:
            continue
        for syn in synonyms:
            if syn in seen or syn in lowered:
                continue
            seen.add(syn)
            extras.append(syn)
            if len(extras) >= max_extra_terms:
                break
        if len(extras) >= max_extra_terms:
            break
    if not extras:
        return q
    return f"{q} {' '.join(extras)}"


def expansion_terms(query: str) -> list[str]:
    """Return only the expansion terms (for logging / soft-retry queries)."""
    expanded = expand_query_concepts(query)
    if expanded == (query or "").strip():
        return []
    original_tokens = {t.lower() for t in _TOKEN_RE.findall(query or "")}
    return [
        t
        for t in _TOKEN_RE.findall(expanded)
        if t.lower() not in original_tokens
    ]
