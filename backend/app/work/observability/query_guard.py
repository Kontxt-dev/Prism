"""Validate Splunk SPL and Elasticsearch DSL before live execution."""

from __future__ import annotations

import json
import re
from typing import Any

from app.core.exceptions import ValidationError

# Destructive / export-style Splunk commands — keep live path read-only.
_SPLUNK_FORBIDDEN = re.compile(
    r"\|\s*("
    r"delete|outputlookup|outputcsv|collect|sendemail|runshellscript|"
    r"script|rest\s+.*(?:POST|DELETE)|map\s+search"
    r")\b",
    re.IGNORECASE,
)
_SPLUNK_WRITE_PREFIX = re.compile(
    r"^\s*(?:\||)\s*(?:delete|update|create|drop)\b",
    re.IGNORECASE,
)

_ES_FORBIDDEN_KEYS = frozenset(
    {
        "script",
        "scripted_upsert",
        "upsert",
        "doc_as_upsert",
        "pipeline",
    }
)
_ES_FORBIDDEN_NESTED = frozenset({"_delete_by_query", "update_by_query", "reindex"})


def validate_splunk_spl(spl: str, *, require_earliest: bool = True) -> str:
    """Return sanitized SPL or raise ValidationError."""
    text = (spl or "").strip()
    if not text:
        raise ValidationError("Splunk search is empty")
    if len(text) > 8_000:
        raise ValidationError("Splunk search exceeds size limit")
    if _SPLUNK_FORBIDDEN.search(text) or _SPLUNK_WRITE_PREFIX.search(text):
        raise ValidationError("Splunk search contains forbidden commands")
    lower = text.lower()
    if require_earliest and "earliest=" not in lower and "earliest =" not in lower:
        raise ValidationError("Splunk search must include an earliest= time bound")
    if "| head" not in lower and "|head" not in lower.replace(" ", ""):
        # Soft append is done by caller; here we only warn via Validation if unbounded.
        # Allow; EventResolver always adds | head N for oneshot builder.
        pass
    return text


def validate_es_dsl(query_dsl: dict[str, Any], *, require_time_filter: bool = True) -> dict[str, Any]:
    """Validate Query DSL is read-only and time-bounded."""
    if not isinstance(query_dsl, dict):
        raise ValidationError("Elasticsearch query must be an object")
    blob = json.dumps(query_dsl).lower()
    for banned in _ES_FORBIDDEN_NESTED:
        if banned in blob:
            raise ValidationError(f"Elasticsearch query forbids {banned}")
    _reject_forbidden_keys(query_dsl)
    if require_time_filter and not _has_range_filter(query_dsl):
        raise ValidationError("Elasticsearch query must include a time range filter")
    size = query_dsl.get("size")
    if size is not None:
        try:
            if int(size) > 100:
                raise ValidationError("Elasticsearch size exceeds limit (100)")
        except (TypeError, ValueError) as exc:
            raise ValidationError("Elasticsearch size must be an integer") from exc
    return query_dsl


def _reject_forbidden_keys(node: Any) -> None:
    if isinstance(node, dict):
        for key, val in node.items():
            if str(key).lower() in _ES_FORBIDDEN_KEYS:
                raise ValidationError(f"Elasticsearch query forbids key '{key}'")
            _reject_forbidden_keys(val)
    elif isinstance(node, list):
        for item in node:
            _reject_forbidden_keys(item)


def _has_range_filter(dsl: dict[str, Any]) -> bool:
    query = dsl.get("query")
    if not isinstance(query, dict):
        return False
    blob = json.dumps(query)
    return '"range"' in blob and (
        "@timestamp" in blob
        or "timestamp" in blob.lower()
        or "gte" in blob
    )
