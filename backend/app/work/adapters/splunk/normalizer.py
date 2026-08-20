from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from app.core.enums import WorkEntityType
from app.work.adapters.base import NormalizedWorkEntity

DEFAULT_FIELD_MAP: dict[str, str] = {
    "timestamp_field": "_time",
    "message_field": "_raw",
    "level_field": "log_level",
    "service_field": "sourcetype",
    "host_field": "host",
    "source_field": "source",
    "stack_field": "stack",
    "exception_field": "exception",
}

_MESSAGE_FALLBACKS = ("_raw", "message", "msg", "log_message")
_LEVEL_FALLBACKS = ("log_level", "level", "severity", "loglevel")
_SERVICE_FALLBACKS = ("sourcetype", "service", "app", "source")
_HOST_FALLBACKS = ("host", "hostname", "computerName")
_SOURCE_FALLBACKS = ("source", "path", "file")
_STACK_FALLBACKS = ("stack", "stack_trace", "error.stack", "exception")
_EXCEPTION_FALLBACKS = ("exception", "error_type", "error", "exception_type")
_TIMESTAMP_FALLBACKS = ("_time", "timestamp", "time", "eventtime")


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
        stack = _first(row, fmap.get("stack_field"), _STACK_FALLBACKS)
        exception = _first(row, fmap.get("exception_field"), _EXCEPTION_FALLBACKS)
        ts_raw = _first(row, fmap.get("timestamp_field"), _TIMESTAMP_FALLBACKS)
        occurred = _parse_ts(ts_raw) or datetime.now(UTC)
        doc_id = str(row.get("_cd") or row.get("_serial") or row.get("id") or hash(message) & 0xFFFFFFFF)

        title_core = exception or (message.split("\n", 1)[0][:160] if message else "splunk event")
        title = f"{title_core} in {service}" if service != "unknown" else title_core

        body_parts = [
            f"Time: {ts_raw or occurred.isoformat()}",
            f"Level: {level}",
            f"Sourcetype: {service}",
        ]
        if host:
            body_parts.append(f"Host: {host}")
        if source:
            body_parts.append(f"Source: {source}")
        if message:
            body_parts.append(f"Message: {message[:1500]}")
        if stack:
            body_parts.append(f"Stack:\n{stack[:2000]}")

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
                "level": level,
                "timestamp": ts_raw or occurred.isoformat(),
                "message": message[:500] if message else None,
                "stack_preview": stack[:800] if stack else None,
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
        if source == "stale_cache":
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
                "level": meta.get("level"),
            },
        }
