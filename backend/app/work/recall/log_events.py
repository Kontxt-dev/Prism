"""Normalize EventResolver / assembler log hits into stable log_event cards."""

from __future__ import annotations

from typing import Any

from app.work.observability.stackless import enrich_stackless_card

# Prompt budget: prefer a handful of signature cards over raw multi-hit dumps.
DEFAULT_CARD_LIMIT = 5

# Titles/messages invented when message_field is missing — not evidence.
_PLACEHOLDER_TEXT = frozenset(
    {
        "log event",
        "splunk event",
        "event",
        "untitled event",
        "error event",
        "unknown",
    }
)


def is_usable_log_event(card: dict[str, Any] | None) -> bool:
    """True when a card has real grounding signal (not a hollow placeholder).

    Placeholder titles like ``log event`` with no route/exception/stack/corr
    must not count as RUNTIME EVIDENCE success.
    """
    if not isinstance(card, dict):
        return False
    title = str(card.get("title") or "").strip().lower()
    message = str(card.get("message") or "").strip()
    message_l = message.lower()
    has_signal = bool(
        card.get("route")
        or card.get("exception_type")
        or card.get("stack_preview")
        or card.get("top_file")
        or card.get("status_code")
        or card.get("trace_id")
        or card.get("request_id")
        or card.get("http_method")
    )
    placeholder = title in _PLACEHOLDER_TEXT or message_l in _PLACEHOLDER_TEXT
    if placeholder and not has_signal:
        return False
    if has_signal:
        return True
    if len(message) >= 8 and message_l not in _PLACEHOLDER_TEXT:
        return True
    if title and title not in _PLACEHOLDER_TEXT and len(title) >= 4:
        return True
    return False


def is_usable_log_hit(hit: dict[str, Any] | None) -> bool:
    """Assembler/EventResolver hit → usable after card mapping."""
    if not isinstance(hit, dict):
        return False
    return is_usable_log_event(hit_to_log_event(hit))


def is_hollow_placeholder_hit(hit: dict[str, Any] | None) -> bool:
    """True for known-bad ``log event`` / empty-message placeholders.

    Sparse digest stubs (count + last_seen only) used by memory-first policy
    are *not* hollow — only invented placeholder titles/messages without signal.
    """
    if not isinstance(hit, dict):
        return True
    meta = hit.get("metadata") if isinstance(hit.get("metadata"), dict) else {}
    title = str(
        hit.get("qualified_name")
        or hit.get("summary")
        or hit.get("title")
        or meta.get("title")
        or ""
    ).strip().lower()
    message = str(meta.get("message") or "").strip().lower()
    samples = meta.get("sample_messages")
    if isinstance(samples, list) and samples:
        message = message or str(samples[0] or "").strip().lower()
    body = str(hit.get("chunk_text") or hit.get("body_snippet") or "").lower()
    if "sample 1: log event" in body or "sample: log event" in body:
        message = message or "log event"
    has_signal = bool(
        meta.get("route")
        or meta.get("exception_type")
        or meta.get("stack_preview")
        or meta.get("top_file")
        or meta.get("status_code")
        or meta.get("trace_id")
        or meta.get("request_id")
        or meta.get("http_method")
    )
    if message and message not in _PLACEHOLDER_TEXT and len(message) >= 8:
        has_signal = True
    # Digest stub without a materialized title — still eligible for memory-first.
    if not title and not message and meta.get("count") is not None:
        return False
    if title in _PLACEHOLDER_TEXT or message in _PLACEHOLDER_TEXT:
        return not has_signal
    return False


def is_persistable_log_entity(entity: Any) -> bool:
    """Skip cold/warm digests that would only surface as hollow ``log event`` cards."""
    meta = getattr(entity, "metadata_json", None) or {}
    if not isinstance(meta, dict):
        meta = {}
    title = str(getattr(entity, "title", None) or "").strip().lower()
    message = str(meta.get("message") or "").strip()
    samples = meta.get("sample_messages")
    if isinstance(samples, list) and samples:
        message = message or str(samples[0] or "").strip()
    cardish = {
        "title": getattr(entity, "title", None) or title,
        "message": message or None,
        "route": meta.get("route"),
        "exception_type": meta.get("exception_type"),
        "stack_preview": meta.get("stack_preview"),
        "top_file": meta.get("top_file"),
        "status_code": meta.get("status_code"),
        "trace_id": meta.get("trace_id"),
        "request_id": meta.get("request_id"),
        "http_method": meta.get("http_method"),
    }
    return is_usable_log_event(cardish)


def hit_to_log_event(hit: dict[str, Any]) -> dict[str, Any]:
    """Map an assembler log hit into a compact, cross-surface card."""
    meta = hit.get("metadata") if isinstance(hit.get("metadata"), dict) else {}
    body = str(hit.get("chunk_text") or hit.get("body_snippet") or "")
    message = _field_from_body(body, "Message:") or _field_from_body(body, "Sample 1:") or _field_from_body(
        body, "Sample:"
    )
    if not message and hit.get("summary"):
        message = str(hit.get("summary"))
    stack = meta.get("stack_preview") or _stack_from_body(body)
    source = "live"
    if hit.get("stale_cache") or hit.get("source") == "stale_cache":
        source = "stale_cache"
    elif hit.get("source") == "memory":
        source = "memory"
    elif hit.get("source") == "live":
        source = "live"
    route = meta.get("route") or _field_from_body(body, "Route:")
    status = meta.get("status_code")
    if status is None:
        status_raw = _field_from_body(body, "Status:")
        status = status_raw
    exception = meta.get("exception_type") or _field_from_body(body, "Exception:")
    logger = meta.get("logger") or meta.get("logger_name")
    http_method = meta.get("http_method") or meta.get("method")
    title_raw = hit.get("qualified_name") or hit.get("summary") or hit.get("name") or ""
    from app.intelligence.path_normalize import repo_path_from_log_frame

    top_file_raw = meta.get("top_file")
    top_file = repo_path_from_log_frame(str(top_file_raw) if top_file_raw else None)
    card = {
        "provider": meta.get("provider") or _provider_from_path(str(hit.get("file_path") or "")),
        "source": source,
        "title": str(title_raw)[:500],
        "level": meta.get("level"),
        "service": meta.get("service"),
        "top_file": top_file,
        "message": (message or "")[:240] or None,
        "stack_preview": (str(stack)[:280] if stack else None),
        "external_url": hit.get("external_url") or meta.get("external_url"),
        "timestamp": meta.get("timestamp"),
        "external_id": meta.get("external_id") or hit.get("name"),
        "score": hit.get("score"),
        "trace_id": meta.get("trace_id"),
        "request_id": meta.get("request_id"),
        "status_code": str(status) if status is not None else None,
        "route": route,
        "exception_type": exception,
        "http_method": str(http_method).upper() if http_method else None,
        "logger": logger,
    }
    return enrich_stackless_card(card)


def _event_dedupe_key(ev: dict[str, Any]) -> str:
    external = str(ev.get("external_id") or "").strip().lower()
    if external:
        return f"id:{external}"
    return "|".join(
        [
            str(ev.get("service") or "").lower(),
            str(ev.get("top_file") or "").lower(),
            str(ev.get("title") or "")[:160].lower(),
            str(ev.get("level") or "").lower(),
        ]
    )


def _source_rank(source: str | None) -> int:
    # Prefer live evidence when collapsing near-duplicates.
    if source == "live":
        return 3
    if source == "memory":
        return 2
    if source == "stale_cache":
        return 1
    return 0


def hits_to_log_events(
    hits: list[dict[str, Any]], *, limit: int = DEFAULT_CARD_LIMIT
) -> list[dict[str, Any]]:
    """Build deduped log cards (default cap keeps prompt tokens low).

    Hollow placeholder cards (e.g. title ``log event`` with no signal) are
    dropped before the limit so they cannot crowd out real Splunk/ES evidence.
    """
    best: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for hit in hits:
        if not isinstance(hit, dict):
            continue
        kind = str(hit.get("kind") or "")
        path = str(hit.get("file_path") or "")
        channels = hit.get("match_channels") or []
        is_log = (
            kind == "log"
            or "event_resolver" in channels
            or "elasticsearch-log" in path
            or "splunk-log" in path
        )
        if not is_log:
            continue
        card = hit_to_log_event(hit)
        if not is_usable_log_event(card):
            continue
        key = _event_dedupe_key(card)
        prev = best.get(key)
        if prev is None:
            best[key] = card
            order.append(key)
            continue
        if _source_rank(card.get("source")) > _source_rank(prev.get("source")):
            best[key] = card
        elif (card.get("score") or 0) > (prev.get("score") or 0):
            best[key] = card
    if not order:
        return []
    return [best[k] for k in order[: max(1, limit)]]


def format_log_events_markdown(events: list[dict[str, Any]], *, limit: int = 12) -> str:
    """Compact markdown for Claude Code MCP / extension agents."""
    if not events:
        return (
            "No application log evidence found. Connect Elasticsearch or Splunk, "
            "bind an index to this project, or widen the query/time window."
        )
    lines = [f"Log evidence ({min(len(events), limit)} of {len(events)}; prefer live over cache):"]
    for i, ev in enumerate(events[:limit], start=1):
        src = ev.get("source") or "live"
        provider = ev.get("provider") or "logs"
        level = ev.get("level") or "?"
        service = ev.get("service") or "?"
        title = (ev.get("title") or "event").replace("\n", " ")[:160]
        lines.append(f"{i}. [{provider}/{src}] {level} {service} — {title}")
        if ev.get("timestamp"):
            lines.append(f"   time: {ev['timestamp']}")
        if ev.get("evidence_quality"):
            lines.append(f"   quality: {ev['evidence_quality']}")
        if ev.get("status_code") or ev.get("route") or ev.get("exception_type"):
            bits = []
            if ev.get("status_code"):
                bits.append(f"status={ev['status_code']}")
            if ev.get("route"):
                bits.append(f"route={ev['route']}")
            if ev.get("exception_type"):
                bits.append(f"exc={ev['exception_type']}")
            lines.append(f"   {' '.join(bits)}")
        if ev.get("trace_id") or ev.get("request_id"):
            corr = ev.get("trace_id") or ev.get("request_id")
            lines.append(f"   corr: {corr}")
        if ev.get("logger"):
            lines.append(f"   logger: {ev['logger']}")
        if ev.get("top_file"):
            lines.append(f"   file: {ev['top_file']}")
        if ev.get("message"):
            lines.append(f"   msg: {str(ev['message']).replace(chr(10), ' ')[:240]}")
        if ev.get("stack_preview"):
            stack_one = str(ev["stack_preview"]).replace("\n", " | ")[:280]
            lines.append(f"   stack: {stack_one}")
        if ev.get("external_url"):
            lines.append(f"   url: {ev['external_url']}")
    return "\n".join(lines)


def _provider_from_path(path: str) -> str:
    if "splunk" in path:
        return "splunk"
    if "elasticsearch" in path or path.startswith("es"):
        return "elasticsearch"
    return "logs"


def _field_from_body(body: str, prefix: str) -> str | None:
    for line in body.splitlines():
        if line.startswith(prefix):
            return line[len(prefix) :].strip() or None
    return None


def _stack_from_body(body: str) -> str | None:
    idx = body.find("Stack:\n")
    if idx < 0:
        idx = body.find("Stack:")
        if idx < 0:
            return None
        return body[idx + len("Stack:") :].strip()[:800] or None
    return body[idx + len("Stack:\n") :].strip()[:800] or None
