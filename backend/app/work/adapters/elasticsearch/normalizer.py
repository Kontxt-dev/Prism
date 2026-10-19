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
    "timestamp_field": "@timestamp",
    "message_field": "message",
    "level_field": "log.level",
    "service_field": "service.name",
    "stack_field": "error.stack_trace",
    "exception_field": "error.type",
    "status_field": "http.response.status_code",
    "route_field": "url.path",
    # min_level is NOT a default — set only on project binding meta when desired.
}


_STACK_FALLBACKS = ("error.stack_trace", "stack_trace", "exception", "error.stack")
_MESSAGE_FALLBACKS = ("message", "msg", "log.original", "event.original")
_LEVEL_FALLBACKS = ("log.level", "level", "severity")
_SERVICE_FALLBACKS = ("service.name", "service", "app", "container.name")
_EXCEPTION_FALLBACKS = ("error.type", "error.code", "exception.type", "exception")
_TIMESTAMP_FALLBACKS = ("@timestamp", "timestamp", "event.created", "time")
_TRACE_FALLBACKS = ("trace.id", "traceId", "request_id", "transaction.id", "req_id")
_STATUS_FALLBACKS = ("http.response.status_code", "status_code", "status", "http.status_code")
_ROUTE_FALLBACKS = ("url.path", "http.request.path", "path", "route")
_LOGGER_FALLBACKS = ("log.logger", "logger", "logger_name", "logger.name", "loggerName")


def _dig(source: dict[str, Any], path: str) -> Any:
    cur: Any = source
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def _first(source: dict[str, Any], preferred: str | None, fallbacks: tuple[str, ...]) -> str:
    candidates = ((preferred,) if preferred else ()) + fallbacks
    for key in candidates:
        if not key:
            continue
        val = _dig(source, key) if "." in key else source.get(key)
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
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            return dt.replace(tzinfo=UTC)
        return dt
    except ValueError:
        return None


class ElasticsearchNormalizer:
    def normalize_hit(
        self,
        hit: dict[str, Any],
        *,
        field_map: dict[str, Any] | None = None,
        kibana_url: str | None = None,
    ) -> NormalizedWorkEntity:
        fmap = {**DEFAULT_FIELD_MAP, **(field_map or {})}
        source = hit.get("_source") if isinstance(hit.get("_source"), dict) else {}
        if not isinstance(source, dict):
            source = {}

        index = str(hit.get("_index") or "")
        doc_id = str(hit.get("_id") or "")
        message = _first(source, fmap.get("message_field"), _MESSAGE_FALLBACKS)
        level = _first(source, fmap.get("level_field"), _LEVEL_FALLBACKS) or "unknown"
        service = _first(source, fmap.get("service_field"), _SERVICE_FALLBACKS) or "unknown"
        field_stack = _first(source, fmap.get("stack_field"), _STACK_FALLBACKS)
        stack = resolve_stack(field_stack=field_stack, message=message)
        exception = _first(source, fmap.get("exception_field"), _EXCEPTION_FALLBACKS)
        ts_raw = _first(source, fmap.get("timestamp_field"), _TIMESTAMP_FALLBACKS)
        trace_id = _first(source, None, _TRACE_FALLBACKS)
        status_code = _first(source, None, _STATUS_FALLBACKS)
        route = _first(source, None, _ROUTE_FALLBACKS)
        logger_name = _first(source, fmap.get("logger_field"), _LOGGER_FALLBACKS)
        from app.work.observability.error_digest import extract_http_ops

        ops = extract_http_ops(message=message, route=route or None, status_code=status_code or None)
        if ops.get("route"):
            route = ops["route"] or route
        if ops.get("status_code") and not status_code:
            status_code = ops["status_code"] or status_code
        http_method = ops.get("http_method")
        occurred = _parse_ts(ts_raw) or datetime.now(UTC)
        frame = top_frame(stack)

        # Never invent the placeholder "log event" — hollow docs stay untitled
        # and are filtered by is_persistable_log_entity / is_usable_log_event.
        title_core = exception or (message.split("\n", 1)[0][:160] if message else "")
        if title_core and service != "unknown":
            title = f"{title_core} in {service}"
        else:
            title = title_core or ""

        body_parts = [
            f"Time: {ts_raw or occurred.isoformat()}",
            f"Level: {level}",
            f"Service: {service}",
        ]
        if status_code:
            body_parts.append(f"Status: {status_code}")
        if route:
            body_parts.append(f"Route: {route}")
        if message:
            body_parts.append(f"Message: {message[:1500]}")
        if stack:
            body_parts.append(f"Stack:\n{stack[:STACK_BODY_CHARS]}")
        if trace_id:
            body_parts.append(f"Trace: {trace_id}")

        external_url = None
        if kibana_url and index and doc_id:
            base = kibana_url.rstrip("/")
            external_url = f"{base}/app/discover#/doc/{index}?id={doc_id}"

        return NormalizedWorkEntity(
            entity_type=WorkEntityType.LOG.value,
            provider="elasticsearch",
            external_id=f"es:{index}:{doc_id}" if index and doc_id else f"es:anon:{hash(title) & 0xFFFFFFFF:x}",
            title=title[:500],
            body_raw="\n".join(body_parts),
            status=level.lower(),
            external_url=external_url,
            metadata_json={
                "index": index,
                "doc_id": doc_id,
                "service": service,
                "exception_type": exception or None,
                "trace_id": trace_id or None,
                "request_id": trace_id or None,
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
        kind = "log"
        file_path = "elasticsearch-log"
        if source in {"stale_cache", "memory"}:
            file_path = "elasticsearch-log-cache"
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
            "kind": kind,
            "match_channels": ["event_resolver"],
            "channel_scores": {"event_resolver": score},
            "source": source,
            "stale_cache": source == "stale_cache",
            "metadata": {
                "provider": "elasticsearch",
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
