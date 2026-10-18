"""Runtime evidence cards: frozen schema, redaction, provenance, pack section.

Target: ~300–500 tokens of runtime evidence total (not per card).
Card fields are the only log text that should reach the LLM pack.
"""

from __future__ import annotations

import re
from typing import Any

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_UUID_RE = re.compile(
    r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b",
    re.I,
)
_BEARER_RE = re.compile(r"(?i)\b(bearer\s+)[A-Za-z0-9\-._~+/]+=*")
_API_KEY_RE = re.compile(
    r"(?i)\b(api[_-]?key|token|secret|password|authorization)\s*[=:]\s*['\"]?([^\s'\"]{8,})"
)
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b")

# Frozen limits — keep pack cheap.
RICH_CARD_LIMIT = 5
DEFAULT_CARD_LIMIT = 5  # was 8; align with research card budget
TARGET_SECTION_TOKENS = 450
_MSG_CHARS = 240
_STACK_CHARS = 280
_TITLE_CHARS = 160

# Allowed keys on a frozen card (everything else dropped before pack).
CARD_KEYS = frozenset(
    {
        "provider",
        "source",
        "title",
        "level",
        "service",
        "top_file",
        "message",
        "stack_preview",
        "external_url",
        "timestamp",
        "external_id",
        "score",
        "trace_id",
        "request_id",
        "status_code",
        "route",
        "exception_type",
        "logger",
        "evidence_quality",
        "provenance",
    }
)


def redact_text(text: str | None, *, max_len: int = 500) -> str | None:
    if not text:
        return None
    out = str(text)
    out = _BEARER_RE.sub(r"\1[REDACTED]", out)
    out = _API_KEY_RE.sub(r"\1=[REDACTED]", out)
    out = _JWT_RE.sub("[REDACTED_JWT]", out)
    out = _EMAIL_RE.sub("[REDACTED_EMAIL]", out)
    if out.count("-") > 8:
        out = _UUID_RE.sub("[REDACTED_ID]", out)
    return out[:max_len] if max_len else out


def freeze_log_event_card(
    card: dict[str, Any],
    *,
    query_plan: dict[str, Any] | None = None,
    query_used: str | None = None,
    index_pattern: str | None = None,
    saved_search_id: str | None = None,
) -> dict[str, Any]:
    """Normalize + redact + drop unknown keys → frozen evidence card."""
    plan = query_plan or {}
    from app.work.observability.stackless import enrich_stackless_card

    enriched = enrich_stackless_card(card)
    out: dict[str, Any] = {
        "provider": enriched.get("provider"),
        "source": enriched.get("source"),
        "title": redact_text(str(enriched.get("title") or ""), max_len=_TITLE_CHARS),
        "level": enriched.get("level"),
        "service": enriched.get("service"),
        "top_file": enriched.get("top_file"),
        "message": redact_text(enriched.get("message"), max_len=_MSG_CHARS),
        "stack_preview": redact_text(enriched.get("stack_preview"), max_len=_STACK_CHARS),
        "external_url": enriched.get("external_url"),
        "timestamp": enriched.get("timestamp"),
        "external_id": enriched.get("external_id"),
        "score": enriched.get("score"),
        "trace_id": enriched.get("trace_id"),
        "request_id": enriched.get("request_id"),
        "status_code": enriched.get("status_code"),
        "route": enriched.get("route"),
        "exception_type": enriched.get("exception_type"),
        "logger": enriched.get("logger"),
        "evidence_quality": enriched.get("evidence_quality"),
        "provenance": {
            "query_used": (
                (query_used or plan.get("terms") or plan.get("terms_or") or "")[:300]
                or None
            ),
            "time_gte": plan.get("time_gte"),
            "time_lte": plan.get("time_lte") or "now",
            "index_pattern": index_pattern or plan.get("index_pattern"),
            "saved_search_id": saved_search_id,
            "external_url": enriched.get("external_url"),
            "source": enriched.get("source"),
            "provider": enriched.get("provider"),
            "evidence_quality": enriched.get("evidence_quality"),
        },
    }
    return {k: v for k, v in out.items() if k in CARD_KEYS and v is not None}


# Back-compat alias
enrich_log_event_card = freeze_log_event_card


def slim_assembler_log_hit(hit: dict[str, Any]) -> dict[str, Any]:
    """Strip fat chunk_text from log hits so packer never sees raw bodies."""
    if not isinstance(hit, dict):
        return hit
    kind = str(hit.get("kind") or "")
    path = str(hit.get("file_path") or "")
    is_log = (
        kind == "log"
        or "elasticsearch-log" in path
        or "splunk-log" in path
        or "event_resolver" in (hit.get("match_channels") or [])
    )
    if not is_log:
        return hit
    slim = dict(hit)
    # Keep a tiny stub for ranking/dedupe; cards carry the real evidence.
    title = str(hit.get("qualified_name") or hit.get("summary") or hit.get("name") or "")
    slim["chunk_text"] = title[:120] or None
    slim["body_snippet"] = title[:120] or None
    return slim


def slim_log_hits(hits: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [slim_assembler_log_hit(h) for h in hits]


def estimate_card_tokens(card: dict[str, Any]) -> int:
    parts = [
        card.get("title"),
        card.get("message"),
        card.get("stack_preview"),
        card.get("service"),
        card.get("top_file"),
        str((card.get("provenance") or {})),
    ]
    text = " ".join(str(p) for p in parts if p)
    return max(1, (len(text) + 3) // 4)


def build_runtime_evidence_section(
    log_events: list[dict[str, Any]],
    *,
    token_budget: int = TARGET_SECTION_TOKENS,
    conclusions: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Named Runtime evidence block — frozen cards only."""
    cards: list[dict[str, Any]] = []
    used = 0
    for ev in log_events:
        frozen = (
            freeze_log_event_card(ev)
            if "provenance" not in ev
            else {k: ev.get(k) for k in CARD_KEYS if ev.get(k) is not None}
        )
        cost = estimate_card_tokens(frozen)
        if used + cost > token_budget and cards:
            break
        cards.append(frozen)
        used += cost
    return {
        "section": "runtime_evidence",
        "token_estimate": used,
        "token_budget": token_budget,
        "target_tokens": TARGET_SECTION_TOKENS,
        "log_events": cards,
        "incident_conclusions": list(conclusions or [])[:3],
        "warnings": (
            ["Runtime evidence truncated to token budget"]
            if len(cards) < len(log_events)
            else []
        ),
    }


def choose_card_limit(*, has_rich_memory: bool) -> int:
    # Always lean; rich memory just stays at the same tight cap.
    _ = has_rich_memory
    return RICH_CARD_LIMIT
