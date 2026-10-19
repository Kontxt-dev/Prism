"""HTTP-aware error digests: enrich warm/cold signatures and rank by query plan.

Cold sync and alert-warm both collapse raw errors into signature digests. Without
method/route on those digests, high-volume PUT noise crowds out DELETE (etc.)
at store time and at recall. This module is the single place that:

1. Extracts HTTP method/route/status from log text
2. Includes them in signature identity + digest metadata
3. Diversifies the digest cap across methods (store)
4. Re-ranks digest/live hits for a LogQueryPlan (recall)
"""

from __future__ import annotations

import re
from collections import defaultdict
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from app.work.adapters.base import NormalizedWorkEntity
    from app.work.recall.log_query import LogQueryPlan

_HTTP_METHODS = ("DELETE", "PUT", "POST", "PATCH", "GET", "HEAD", "OPTIONS")
_METHOD_RE = re.compile(
    r"(?i)\b(" + "|".join(_HTTP_METHODS) + r")\b"
    r"(?:\s+(?:method\s+)?(?:on\s+)?)?"
    r"(/[^\s]+)?"
)
# FastAPI / uvicorn style: DELETE /api/tasks/1 -> 500
_ACCESS_RE = re.compile(
    r"(?i)\b(" + "|".join(_HTTP_METHODS) + r")\s+"
    r"(/[^\s]+)"
    r"(?:\s*->\s*(\d{3})|\s+HTTP/\d(?:\.\d)?|\s+(\d{3})\b)?"
)
_OUTCOME_METHOD = (
    (re.compile(r"(?i)\b(?:was\s+)?not\s+deleted\b|\bfailed\s+to\s+delete\b|\bdelete\s+failed\b"), "DELETE"),
    (re.compile(r"(?i)\b(?:was\s+)?not\s+updated\b|\bfailed\s+to\s+update\b|\bupdate\s+failed\b|\bnot\s+able\s+to\s+update\b"), "PUT"),
    (re.compile(r"(?i)\b(?:was\s+)?not\s+created\b|\bfailed\s+to\s+create\b|\bcreate\s+failed\b|\bnot\s+able\s+to\s+create\b"), "POST"),
    (re.compile(r"(?i)\bnot\s+able\s+to\s+delete\b|\bunable\s+to\s+delete\b|\bcan'?t\s+delete\b"), "DELETE"),
)


def extract_http_ops(
    *,
    message: str | None = None,
    route: str | None = None,
    method: str | None = None,
    status_code: str | None = None,
) -> dict[str, str | None]:
    """Pull method/route/status from structured fields or free-text log lines."""
    msg = (message or "").strip()
    out_method = (method or "").strip().upper() or None
    out_route = (route or "").strip() or None
    out_status = str(status_code).strip() if status_code not in (None, "") else None

    if out_method and out_method not in _HTTP_METHODS:
        out_method = None

    if msg:
        m = _ACCESS_RE.search(msg)
        if m:
            out_method = out_method or m.group(1).upper()
            out_route = out_route or m.group(2).rstrip(".,;:)")
            out_status = out_status or (m.group(3) or m.group(4) or None)
        elif not out_method:
            m2 = _METHOD_RE.search(msg)
            if m2:
                out_method = m2.group(1).upper()
                if m2.group(2) and not out_route:
                    out_route = m2.group(2).rstrip(".,;:)")

    if out_route:
        out_route = out_route.rstrip(".,;:)'\"")
        if not out_route.startswith("/"):
            out_route = None

    return {
        "http_method": out_method,
        "route": out_route,
        "status_code": out_status,
    }


def http_methods_from_query(query: str) -> list[str]:
    """Detect HTTP verbs the user is asking about (for LogQueryPlan)."""
    q = query or ""
    found: list[str] = []
    for meth in _HTTP_METHODS:
        if re.search(rf"(?i)\b{meth}\b", q):
            found.append(meth)
    for rx, meth in _OUTCOME_METHOD:
        if rx.search(q) and meth not in found:
            found.append(meth)
    return found


def enrich_entity_http_ops(entity: "NormalizedWorkEntity") -> dict[str, str | None]:
    """Ensure metadata carries http_method/route/status for digest identity."""
    meta = dict(entity.metadata_json or {})
    ops = extract_http_ops(
        message=str(meta.get("message") or entity.title or entity.body_raw or ""),
        route=str(meta.get("route") or "") or None,
        method=str(meta.get("http_method") or meta.get("method") or "") or None,
        status_code=meta.get("status_code"),
    )
    if ops.get("http_method"):
        meta["http_method"] = ops["http_method"]
    if ops.get("route"):
        meta["route"] = ops["route"]
    if ops.get("status_code") and not meta.get("status_code"):
        meta["status_code"] = ops["status_code"]
    entity.metadata_json = meta
    return ops


def signature_ops_material(meta: dict[str, Any]) -> str:
    """Extra signature material so PUT vs DELETE do not share one digest."""
    method = str(meta.get("http_method") or "").upper()
    route = str(meta.get("route") or "")
    # Normalize /api/tasks/123 -> /api/tasks/{id}
    route_n = re.sub(r"/\d+", "/{id}", route) if route else ""
    if not method and not route_n:
        return ""
    return f"{method}|{route_n}"


def select_digests_for_store(
    digests: list["NormalizedWorkEntity"], *, cap: int
) -> list["NormalizedWorkEntity"]:
    """Cap digests while keeping representation across HTTP methods.

    Sorted input is typically count-desc; round-robin by http_method so a
    high-volume PUT cluster cannot erase every DELETE signature from cold/warm
    store. Hollow placeholder digests (no message/route/exception) are dropped.
    """
    from app.work.recall.log_events import is_persistable_log_entity

    digests = [d for d in digests if is_persistable_log_entity(d)]
    if cap <= 0 or len(digests) <= cap:
        return list(digests)

    by_method: dict[str, list[NormalizedWorkEntity]] = defaultdict(list)
    for d in digests:
        meta = d.metadata_json or {}
        key = str(meta.get("http_method") or "OTHER").upper()
        by_method[key].append(d)

    # Prefer named methods before OTHER when filling slots.
    keys = sorted(by_method.keys(), key=lambda k: (0 if k != "OTHER" else 1, k))
    idxs = {k: 0 for k in keys}
    out: list[NormalizedWorkEntity] = []
    while len(out) < cap:
        progressed = False
        for k in keys:
            i = idxs[k]
            bucket = by_method[k]
            if i < len(bucket):
                out.append(bucket[i])
                idxs[k] = i + 1
                progressed = True
                if len(out) >= cap:
                    break
        if not progressed:
            break
    return out


def _hit_ops_blob(hit: dict[str, Any]) -> str:
    meta = hit.get("metadata") if isinstance(hit.get("metadata"), dict) else {}
    parts = [
        str(meta.get("http_method") or meta.get("method") or ""),
        str(meta.get("route") or ""),
        str(meta.get("status_code") or ""),
        str(meta.get("message") or ""),
        str(hit.get("summary") or ""),
        str(hit.get("qualified_name") or ""),
        str(hit.get("chunk_text") or hit.get("body_snippet") or "")[:800],
    ]
    # sample_messages on digests
    samples = meta.get("sample_messages")
    if isinstance(samples, list):
        parts.extend(str(s) for s in samples[:3])
    return " ".join(parts).lower()


def digests_cover_plan(hits: list[dict[str, Any]], plan: "LogQueryPlan") -> bool:
    """True when at least one digest/hit mentions the planned HTTP method."""
    methods = [m.lower() for m in (getattr(plan, "http_methods", None) or [])]
    if not methods:
        return True
    if not hits:
        return False
    for hit in hits[:12]:
        blob = _hit_ops_blob(hit)
        if any(m.lower() in blob for m in methods):
            return True
    return False


def rank_hits_for_plan(
    hits: list[dict[str, Any]], plan: "LogQueryPlan | None"
) -> list[dict[str, Any]]:
    """Boost hits that match planned HTTP method/route; keep count as tie-break."""
    if not hits:
        return []
    methods = [m.upper() for m in (getattr(plan, "http_methods", None) or [])] if plan else []
    routes = [r.lower() for r in (getattr(plan, "routes", None) or [])] if plan else []
    if not methods and not routes:
        return list(hits)

    def _key(hit: dict[str, Any]) -> tuple:
        meta = hit.get("metadata") if isinstance(hit.get("metadata"), dict) else {}
        blob = _hit_ops_blob(hit)
        method_hit = 0
        for m in methods:
            if m.lower() in blob or str(meta.get("http_method") or "").upper() == m:
                method_hit = 2
                break
            # Strong negative: wrong method present when we asked for another
            for other in _HTTP_METHODS:
                if other == m:
                    continue
                if re.search(rf"\b{other.lower()}\b", blob) and m.lower() not in blob:
                    method_hit = -1
                    break
        route_hit = 0
        for r in routes:
            if r and r in blob:
                route_hit = 1
                break
        try:
            count = int(meta.get("count") or hit.get("digest_count") or 0)
        except (TypeError, ValueError):
            count = 0
        last = str(meta.get("last_seen") or meta.get("timestamp") or hit.get("timestamp") or "")
        score = float(hit.get("score") or 0)
        return (method_hit, route_hit, count, last, score)

    return sorted(hits, key=_key, reverse=True)
