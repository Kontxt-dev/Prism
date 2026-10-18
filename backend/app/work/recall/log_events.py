"""Normalize EventResolver / assembler log hits into stable log_event cards."""

from __future__ import annotations

from typing import Any

from app.work.observability.stackless import enrich_stackless_card

# Prompt budget: prefer a handful of signature cards over raw multi-hit dumps.
DEFAULT_CARD_LIMIT = 5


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
    card = {
        "provider": meta.get("provider") or _provider_from_path(str(hit.get("file_path") or "")),
        "source": source,
        "title": str(hit.get("qualified_name") or hit.get("summary") or hit.get("name") or "log event")[:500],
        "level": meta.get("level"),
        "service": meta.get("service"),
        "top_file": meta.get("top_file"),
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
    """Build deduped log cards (default cap keeps prompt tokens low)."""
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
