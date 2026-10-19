from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from app.core.enums import WorkEntityType
from app.work.adapters.base import NormalizedWorkEntity
from app.work.adapters.log_stack import (
    STACK_BODY_CHARS,
    STACK_PREVIEW_CHARS,
    resolve_stack,
    top_frame,
)

DEFAULT_FIELD_MAP: dict[str, str] = {
    "timestamp_field": "_time",
    "message_field": "_raw",
    "level_field": "log_level",
    "service_field": "sourcetype",
    "host_field": "host",
    "source_field": "source",
    "stack_field": "stack",
    "exception_field": "exception",
    "status_field": "status",
    "route_field": "uri_path",
}

_MESSAGE_FALLBACKS = ("_raw", "message", "msg", "log_message")
_LEVEL_FALLBACKS = ("log_level", "level", "severity", "loglevel")
_SERVICE_FALLBACKS = ("sourcetype", "service", "app", "source")
_HOST_FALLBACKS = ("host", "hostname", "computerName")
_SOURCE_FALLBACKS = ("source", "path", "file")
_STACK_FALLBACKS = ("stack", "stack_trace", "error.stack", "exception")
_EXCEPTION_FALLBACKS = ("exception", "error_type", "error", "exception_type")
_TIMESTAMP_FALLBACKS = ("_time", "timestamp", "time", "eventtime")
_LOGGER_FALLBACKS = ("logger", "logger_name", "log_logger", "classname")
_STATUS_FALLBACKS = ("status", "status_code", "http_status", "http.status_code")
_ROUTE_FALLBACKS = ("route", "uri_path", "url", "path", "http_path")


def _first(row: dict[str, Any], preferred: str | None, fallbacks: tuple[str, ...]) -> str:
    candidates = ((preferred,) if preferred else ()) + fallbacks
    for key in candidates:
        if not key:
            continue
        val = row.get(key)
        if val is None:
            continue
        text = str(val).strip()
        if text:
            return text
    return ""


def _parse_ts(value: str | None) -> datetime | None:
    if not value:
        return None
    raw = value.strip()
    # Splunk often returns epoch seconds as string.
    try:
        if raw.replace(".", "", 1).isdigit():
            return datetime.fromtimestamp(float(raw), tz=UTC)
    except (ValueError, OSError, OverflowError):
        pass
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            return dt.replace(tzinfo=UTC)
        return dt
    except ValueError:
        return None


class SplunkNormalizer:
    def normalize_result(
        self,
        row: dict[str, Any],
        *,
        index: str,
        field_map: dict[str, Any] | None = None,
        splunk_web_url: str | None = None,
    ) -> NormalizedWorkEntity:
        fmap = {**DEFAULT_FIELD_MAP, **(field_map or {})}
        message = _first(row, fmap.get("message_field"), _MESSAGE_FALLBACKS)
        level = _first(row, fmap.get("level_field"), _LEVEL_FALLBACKS) or "unknown"
        service = _first(row, fmap.get("service_field"), _SERVICE_FALLBACKS) or "unknown"
        host = _first(row, fmap.get("host_field"), _HOST_FALLBACKS)
        source = _first(row, fmap.get("source_field"), _SOURCE_FALLBACKS)
        field_stack = _first(row, fmap.get("stack_field"), _STACK_FALLBACKS)
        stack = resolve_stack(field_stack=field_stack, message=message)
        exception = _first(row, fmap.get("exception_field"), _EXCEPTION_FALLBACKS)
        ts_raw = _first(row, fmap.get("timestamp_field"), _TIMESTAMP_FALLBACKS)
        logger_name = _first(row, fmap.get("logger_field"), _LOGGER_FALLBACKS)
        status_code = _first(row, None, _STATUS_FALLBACKS)
        route = _first(row, None, _ROUTE_FALLBACKS)
        from app.work.observability.error_digest import extract_http_ops

        ops = extract_http_ops(message=message, route=route or None, status_code=status_code or None)
        if ops.get("route"):
            route = ops["route"] or route
        if ops.get("status_code") and not status_code:
            status_code = ops["status_code"] or status_code
        http_method = ops.get("http_method")
        occurred = _parse_ts(ts_raw) or datetime.now(UTC)
        doc_id = str(row.get("_cd") or row.get("_serial") or row.get("id") or hash(message) & 0xFFFFFFFF)
        frame = top_frame(stack)

        # Never invent the placeholder "splunk event" — hollow rows stay untitled.
        title_core = exception or (message.split("\n", 1)[0][:160] if message else "")
        if title_core and service != "unknown":
            title = f"{title_core} in {service}"
        else:
            title = title_core or ""

        body_parts = [
            f"Time: {ts_raw or occurred.isoformat()}",
            f"Level: {level}",
            f"Sourcetype: {service}",
        ]
        if host:
            body_parts.append(f"Host: {host}")
        if source:
            body_parts.append(f"Source: {source}")
        if status_code:
            body_parts.append(f"Status: {status_code}")
        if route:
            body_parts.append(f"Route: {route}")
        if message:
            body_parts.append(f"Message: {message[:1500]}")
        if stack:
            body_parts.append(f"Stack:\n{stack[:STACK_BODY_CHARS]}")

        external_url = None
        if splunk_web_url:
            external_url = splunk_web_url.rstrip("/")

        return NormalizedWorkEntity(
            entity_type=WorkEntityType.LOG.value,
            provider="splunk",
            external_id=f"splunk:{index}:{doc_id}",
            title=title[:500],
            body_raw="\n".join(body_parts),
            status=level.lower(),
            external_url=external_url,
            metadata_json={
                "index": index,
                "doc_id": doc_id,
                "service": service,
                "host": host or None,
                "source": source or None,
                "exception_type": exception or None,
                "trace_id": _first(row, None, ("trace_id", "trace.id", "request_id", "req_id")) or None,
                "request_id": _first(row, None, ("request_id", "req_id", "trace_id")) or None,
                "status_code": status_code or None,
                "route": route or None,
                "http_method": http_method,
                "logger": logger_name or None,
                "level": level,
                "timestamp": ts_raw or occurred.isoformat(),
                "message": message[:500] if message else None,
                "stack_preview": stack[:STACK_PREVIEW_CHARS] if stack else None,
                "top_file": frame or None,
            },
            source_updated_at=occurred,
        )

    def to_assembler_hit(
        self,
        entity: NormalizedWorkEntity,
        *,
        score: float = 0.85,
        source: str = "live",
    ) -> dict[str, Any]:
        meta = entity.metadata_json or {}
        file_path = "splunk-log"
        if source in {"stale_cache", "memory"}:
            file_path = "splunk-log-cache"
        return {
            "hit_id": f"log:{entity.external_id}",
            "symbol_id": None,
            "qualified_name": entity.title or entity.external_id,
            "name": entity.external_id,
            "file_path": file_path,
            "chunk_text": entity.body_raw,
            "body_snippet": (entity.body_raw or "")[:800],
            "start_line": None,
            "end_line": None,
            "signature": None,
            "summary": entity.title,
            "score": score,
            "kind": "log",
            "match_channels": ["event_resolver"],
            "channel_scores": {"event_resolver": score},
            "source": source,
            "stale_cache": source == "stale_cache",
            "metadata": {
                "provider": "splunk",
                "external_id": entity.external_id,
                "service": meta.get("service"),
                "exception_type": meta.get("exception_type"),
                "trace_id": meta.get("trace_id"),
                "request_id": meta.get("request_id"),
                "status_code": meta.get("status_code"),
                "route": meta.get("route"),
                "logger": meta.get("logger"),
                "level": meta.get("level"),
                "timestamp": meta.get("timestamp"),
                "top_file": meta.get("top_file"),
                "stack_preview": meta.get("stack_preview"),
                "count": meta.get("count"),
                "first_seen": meta.get("first_seen"),
                "last_seen": meta.get("last_seen"),
                "is_signature_digest": meta.get("is_signature_digest"),
            },
        }
