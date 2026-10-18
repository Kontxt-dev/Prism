"""Pure catalog routing helpers (no DB / SQLAlchemy deps)."""

from __future__ import annotations

from typing import Any

from app.work.observability.stackless import (
    path_hints_for_services,
    path_hints_from_service_entry,
)


def get_service_map(binding: Any) -> dict[str, Any]:
    meta = getattr(binding, "external_meta_json", None) or {}
    raw = meta.get("service_map") or {}
    return raw if isinstance(raw, dict) else {}


def resolve_index_for_service(
    binding: Any, services: list[str]
) -> tuple[str | None, dict[str, Any] | None]:
    """Return (index_override, service_entry) when service_map matches."""
    smap = get_service_map(binding)
    if not smap or not services:
        return None, None
    # Exact key only (case-insensitive). Substring matching mis-routes
    # e.g. "pay" → "payment" / "api" → many services.
    for svc in services:
        key = str(svc).strip()
        entry = smap.get(key) or smap.get(key.lower())
        if isinstance(entry, dict) and entry.get("index"):
            return str(entry["index"]), entry
        key_l = key.lower()
        for map_key, val in smap.items():
            if not isinstance(val, dict) or not val.get("index"):
                continue
            if str(map_key).lower() == key_l:
                return str(val["index"]), val
    return None, None


def resolve_code_paths_for_service(
    binding: Any,
    services: list[str],
    *,
    routes: list[str] | None = None,
) -> list[str]:
    """Code path hints from service_map (default_paths / route_map)."""
    return path_hints_for_services(
        get_service_map(binding), services=services, routes=routes
    )


# Re-export for callers that already import catalog_routing.
__all__ = [
    "get_service_map",
    "resolve_index_for_service",
    "find_matching_saved_search",
    "resolve_code_paths_for_service",
    "path_hints_from_service_entry",
]


def find_matching_saved_search(
    catalog: dict[str, Any] | None,
    *,
    services: list[str],
    terms: list[str],
) -> dict[str, Any] | None:
    saved = (catalog or {}).get("saved_searches") or []
    if not isinstance(saved, list) or not saved:
        return None
    svc_l = {s.lower() for s in services}
    term_l = {t.lower() for t in terms if len(t) > 2}
    best: dict[str, Any] | None = None
    best_score = 0
    for item in saved:
        if not isinstance(item, dict):
            continue
        blob = " ".join(
            str(item.get(k) or "") for k in ("title", "search", "description", "name")
        ).lower()
        score = 0
        if any(s in blob for s in svc_l):
            score += 3
        score += sum(1 for t in term_l if t in blob)
        if score > best_score:
            best_score = score
            best = item
    return best if best_score >= 2 else None
