"""Resolve field_map against catalog field lists before live queries."""

from __future__ import annotations

from typing import Any

# Preferred key → fallback candidates when catalog proves the preferred field missing.
_FALLBACKS: dict[str, tuple[str, ...]] = {
    "service_field": ("service.name", "service", "app", "sourcetype", "container.name"),
    "message_field": ("message", "msg", "log.original", "_raw", "event.original"),
    "level_field": ("log.level", "level", "severity", "log_level"),
    "stack_field": ("error.stack_trace", "stack_trace", "stack", "exception", "error.stack"),
    "exception_field": ("error.type", "error.code", "exception.type", "exception", "error"),
    "timestamp_field": ("@timestamp", "timestamp", "_time", "event.created", "time"),
    "status_field": (
        "http.response.status_code",
        "status_code",
        "status",
        "http.status_code",
        "http_status",
    ),
    "route_field": (
        "url.path",
        "http.request.path",
        "path",
        "route",
        "uri_path",
        "http_path",
    ),
}

# Keys used in terms aggregations — must be aggregatable (.keyword / keyword / numeric).
_AGG_KEYS = frozenset(
    {
        "service_field",
        "level_field",
        "status_field",
        "route_field",
        "exception_field",
    }
)

def _normalize_catalog_fields(fields: list[Any] | None) -> set[str]:
    out: set[str] = set()
    for f in fields or []:
        if isinstance(f, str):
            out.add(f)
        elif isinstance(f, dict):
            name = f.get("name") or f.get("field") or f.get("key")
            if name:
                out.add(str(name))
    return out


def _as_field_meta(field_meta: list[Any] | None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for m in field_meta or []:
        if isinstance(m, dict) and m.get("name"):
            out.append(m)
        elif isinstance(m, str):
            out.append({"name": m, "type": "unknown", "aggregatable": True})
    return out


def field_in_catalog(field: str, catalog: set[str]) -> bool:
    if not catalog:
        return True  # unknown catalog → don't block
    if field in catalog:
        return True
    # Nested / suffix match (e.g. catalog has "service.name.keyword")
    return any(
        c == field or c.startswith(field + ".") or c.endswith("." + field) for c in catalog
    )


def prefer_aggregatable_name(
    field: str,
    field_meta: list[Any] | None,
) -> str | None:
    """Prefer an aggregatable sibling (usually ``.keyword``) for terms aggs.

    Returns the best field name to use, or ``None`` when ``field`` is empty.
    Without mapping meta, returns ``field`` unchanged (and tries ``.keyword``
    only when that exact name appears in a name-only catalog passed as meta).
    """
    name = (field or "").strip()
    if not name:
        return None
    meta_list = _as_field_meta(field_meta)
    if not meta_list:
        return name

    by_name = {str(m["name"]): m for m in meta_list}
    keyword_sib = f"{name}.keyword"

    current = by_name.get(name)
    # Already aggregatable keyword/numeric.
    if current and current.get("aggregatable") and str(current.get("type") or "") != "text":
        return name
    # Explicit .keyword subfield in catalog.
    if keyword_sib in by_name:
        sib = by_name[keyword_sib]
        if sib.get("aggregatable", True):
            return keyword_sib
    # Catalog flagged text-with-keyword without listing the subfield.
    if current and current.get("has_keyword_subfield"):
        return keyword_sib
    # Name-only catalogs: if ``foo.keyword`` exists as a bare name entry, prefer it.
    if current is None and keyword_sib in by_name:
        return keyword_sib
    # Analyzed text with no keyword sibling — keep name but callers may warn.
    return name


def resolve_field_map(
    field_map: dict[str, Any] | None,
    catalog_fields: list[Any] | None,
    field_meta: list[Any] | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """Return (resolved_map, warnings). Prefer catalog-proven + aggregatable fields."""
    fmap = dict(field_map or {})
    catalog = _normalize_catalog_fields(catalog_fields)
    # field_meta may be passed separately or embedded as dict entries in catalog_fields.
    meta = _as_field_meta(field_meta)
    if not meta and catalog_fields:
        meta = _as_field_meta(
            [f for f in catalog_fields if isinstance(f, dict)]
        )
    warnings: list[str] = []
    if not catalog and not meta:
        return fmap, warnings
    if not catalog:
        catalog = _normalize_catalog_fields(meta)

    for key, fallbacks in _FALLBACKS.items():
        preferred = str(fmap.get(key) or (fallbacks[0] if fallbacks else "")).strip()
        if preferred and field_in_catalog(preferred, catalog):
            fmap[key] = preferred
            continue
        chosen = None
        for cand in fallbacks:
            if field_in_catalog(cand, catalog):
                chosen = cand
                break
        if chosen:
            if preferred and preferred != chosen:
                warnings.append(
                    f"{key}: '{preferred}' not in catalog; using '{chosen}'"
                )
            fmap[key] = chosen
        elif preferred:
            warnings.append(
                f"{key}: '{preferred}' not found in catalog fields "
                f"({len(catalog)} known) — query may return empty"
            )
            fmap[key] = preferred

    # Upgrade terms-agg fields to aggregatable (.keyword) when mappings say so.
    for key in _AGG_KEYS:
        raw = fmap.get(key)
        if not raw:
            continue
        upgraded = prefer_aggregatable_name(str(raw), meta or list(catalog))
        if upgraded and upgraded != raw:
            warnings.append(f"{key}: using aggregatable '{upgraded}' (was '{raw}')")
            fmap[key] = upgraded
        elif upgraded:
            fmap[key] = upgraded
        # Warn when still pointing at analyzed text.
        if meta:
            by_name = {str(m["name"]): m for m in meta}
            cur = by_name.get(str(fmap.get(key) or ""))
            if cur and str(cur.get("type") or "") == "text" and not cur.get("aggregatable"):
                warnings.append(
                    f"{key}: '{fmap[key]}' is analyzed text — terms aggs may be empty"
                )
    return fmap, warnings
