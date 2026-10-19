"""Single gate for vague log asks: defaults, clarify, discovery, narrow."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from app.work.observability.live_policy import (
    freshness_time_gte,
    prefer_live,
    wants_now_freshness,
)
from app.work.recall.log_query import LogQueryPlan

_GENERIC_TERMS = frozenset(
    {
        "error",
        "errors",
        "exception",
        "timeout",
        "traceback",
        "fail",
        "failed",
        "failing",
        "fail*",
        "panic",
        "crash",
        "500",
        "5xx",
    }
)
_VAGUE_TERM_CUES = frozenset(
    {
        "something",
        "broken",
        "issue",
        "issues",
        "problem",
        "problems",
        "wrong",
        "help",
        "check",
        "looking",
        "please",
        "weird",
        "strange",
        "app",
        "application",
        "system",
        "prod",
        "production",
    }
)

_CLARIFY_NO_SERVICE = (
    "Which service is affected, or do you have a request_id "
    "or approximate time window?"
)


def is_vague_log_plan(plan: LogQueryPlan) -> bool:
    """True when the plan is mostly defaults — broad search, little user signal."""
    if prefer_live(plan):
        return False
    if plan.services:
        return False
    if plan.status_codes:
        return False
    terms = {t.lower().rstrip("*") for t in (plan.terms or [])}
    generic = {g.rstrip("*") for g in _GENERIC_TERMS}
    specific = terms - generic - _VAGUE_TERM_CUES
    if specific:
        return False
    gte = (plan.time_gte or "").lower()
    if gte.endswith("m") or (gte.startswith("now-") and gte.endswith("h")):
        try:
            if gte.endswith("m"):
                return False
            num = int(gte.removeprefix("now-").rstrip("h"))
            if num <= 2:
                return False
        except ValueError:
            pass
    return True


def prepare_log_plan(
    plan: LogQueryPlan,
    bindings: list[Any],
    *,
    query: str | None = None,
) -> tuple[LogQueryPlan, dict[str, Any]]:
    """One gate: vague detect → defaults → clarify / discovery → agg-first.

    Ownership rules:
    - ``prefer_aggregations`` is set here once when mode != investigate
      (plus narrow_plan_to_service keeps it on for the second pass).
    - Vague + default_service → record default but leave services empty
      for discovery (wrong default is worse than none).
    - Vague + no default → hard clarify (block live).
    - Specific ask + no service → apply default_service as a hard filter.
    """
    user_named_service = bool(plan.services)
    vague = is_vague_log_plan(plan)
    now_fresh = wants_now_freshness(query)
    trace: dict[str, Any] = {
        "vague": vague,
        "now_freshness": now_fresh,
        "default_service": None,
        "service_from_default": False,
        "discover_service": False,
        "default_time_gte": None,
        "default_paths": [],
        "needs_clarify": False,
        "clarify_blocks_live": False,
        "clarifying_question": None,
        "user_named_service": user_named_service,
    }

    default_service, default_time, default_paths = _read_binding_defaults(bindings)

    out = plan
    # Time tighten for freshness / vague wide windows.
    if now_fresh and (out.time_gte or "") in {"now-24h", "now-7d"}:
        tightened = freshness_time_gte()
        out = replace(out, time_gte=tightened)
        trace["default_time_gte"] = tightened
    elif vague and (out.time_gte or "") in {"now-7d"}:
        tightened = default_time or "now-24h"
        out = replace(out, time_gte=tightened)
        trace["default_time_gte"] = tightened

    if not user_named_service and default_service:
        trace["default_service"] = default_service
        trace["service_from_default"] = True
        if vague:
            # Discover first — do not hard-filter on a possibly wrong default.
            trace["discover_service"] = True
        else:
            out = replace(out, services=[default_service])

    seen: set[str] = set()
    paths: list[str] = []
    for p in default_paths:
        if p not in seen:
            seen.add(p)
            paths.append(p)
    trace["default_paths"] = paths[:8]

    # Soft hint only — do not block live (chat/MCP keep working without a
    # dedicated clarify UI). Discovery / defaults still narrow afterward.
    if vague and not out.services and not trace["discover_service"]:
        trace["needs_clarify"] = True
        trace["clarify_blocks_live"] = False
        trace["clarifying_question"] = _CLARIFY_NO_SERVICE

    # Single owner for agg-first (search mode). Investigate keeps exemplars.
    if out.mode != "investigate" and not out.prefer_aggregations:
        out = replace(out, prefer_aggregations=True)

    return out, trace


# Back-compat alias — callers / tests may still use the old name.
def apply_binding_defaults(
    plan: LogQueryPlan,
    bindings: list[Any],
    *,
    query: str | None = None,
) -> tuple[LogQueryPlan, dict[str, Any]]:
    return prepare_log_plan(plan, bindings, query=query)


def _read_binding_defaults(
    bindings: list[Any],
) -> tuple[str | None, str | None, list[str]]:
    default_service: str | None = None
    default_time: str | None = None
    default_paths: list[str] = []
    for binding in bindings:
        meta = getattr(binding, "external_meta_json", None) or {}
        if not isinstance(meta, dict):
            continue
        if not default_service:
            ds = meta.get("default_service")
            if ds:
                default_service = str(ds).strip() or None
            smap = meta.get("service_map") or {}
            if not default_service and isinstance(smap, dict) and len(smap) == 1:
                default_service = str(next(iter(smap.keys()))).strip() or None
            if default_service and isinstance(smap, dict):
                entry = smap.get(default_service) or smap.get(default_service.lower())
                if isinstance(entry, dict):
                    for key in ("default_paths", "paths", "code_paths"):
                        raw = entry.get(key)
                        if isinstance(raw, list):
                            default_paths.extend(str(p) for p in raw if p)
                        elif isinstance(raw, str) and raw.strip():
                            default_paths.append(raw.strip())
            if meta.get("default_paths"):
                raw = meta["default_paths"]
                if isinstance(raw, list):
                    default_paths.extend(str(p) for p in raw if p)
        if not default_time and meta.get("default_time_gte"):
            default_time = str(meta["default_time_gte"]).strip() or None
    return default_service, default_time, default_paths


def top_service_from_aggregations(
    aggregations: list[dict[str, Any]],
    *,
    min_share: float = 0.4,
) -> str | None:
    """Pick a dominant service bucket from EventResolver agg traces."""
    by_service = [
        a
        for a in aggregations
        if isinstance(a, dict) and str(a.get("name") or "") == "by_service"
    ]
    if not by_service:
        return None
    total = sum(int(a.get("count") or 0) for a in by_service)
    if total <= 0:
        return None
    best = max(by_service, key=lambda a: int(a.get("count") or 0))
    count = int(best.get("count") or 0)
    key = best.get("key")
    if key is None or count / total < min_share:
        return None
    name = str(key).strip()
    if not name or name.lower() in {"unknown", "n/a", "-"}:
        return None
    return name


def resolve_narrow_target(
    *,
    top_svc: str | None,
    held_default: str | None,
) -> tuple[str | None, dict[str, Any]]:
    """Pick narrow-pass service + optional conflict note (one place)."""
    extra: dict[str, Any] = {}
    if held_default and top_svc and top_svc.lower() != held_default.lower():
        extra["default_service_conflict"] = {
            "configured": held_default,
            "observed": top_svc,
        }
        extra["clarifying_question"] = (
            f"Binding default_service is “{held_default}” but live "
            f"aggregations are dominated by “{top_svc}”. Using observed "
            f"service; set default_service if this is wrong."
        )
        return top_svc, extra
    if top_svc:
        return top_svc, extra
    if held_default:
        return held_default, extra
    return None, extra


def default_service_miss_question(held_default: str) -> str:
    return (
        f"No live log signal found (default_service “{held_default}” "
        "was not trusted as a hard filter). Name a service, request_id, "
        "or time window."
    )


def narrow_plan_to_service(plan: LogQueryPlan, service: str) -> LogQueryPlan:
    return replace(plan, services=[service], prefer_aggregations=True)


def rank_digest_hits(
    hits: list[dict[str, Any]],
    plan: "LogQueryPlan | None" = None,
) -> list[dict[str, Any]]:
    """Hottest digests first; when plan has HTTP methods, prefer matching ops."""
    from app.work.observability.error_digest import rank_hits_for_plan

    def _key(hit: dict[str, Any]) -> tuple[int, str, float]:
        meta = hit.get("metadata") if isinstance(hit.get("metadata"), dict) else {}
        count = 0
        try:
            count = int(meta.get("count") or hit.get("digest_count") or 0)
        except (TypeError, ValueError):
            count = 0
        last = str(
            meta.get("last_seen")
            or meta.get("timestamp")
            or hit.get("timestamp")
            or ""
        )
        score = float(hit.get("score") or 0)
        return (count, last, score)

    ranked = sorted(hits, key=_key, reverse=True)
    if plan is not None and getattr(plan, "http_methods", None):
        return rank_hits_for_plan(ranked, plan)
    return ranked


def project_digest_terms(
    hits: list[dict[str, Any]], *, limit: int = 4
) -> list[str]:
    """Optional term seeds from hottest digest titles (personalized vague padding)."""
    ranked = rank_digest_hits(hits)
    terms: list[str] = []
    seen: set[str] = set()
    for hit in ranked[:8]:
        meta = hit.get("metadata") if isinstance(hit.get("metadata"), dict) else {}
        for raw in (
            meta.get("exception_type"),
            hit.get("qualified_name"),
            hit.get("summary"),
        ):
            if not raw:
                continue
            token = str(raw).split()[0].strip("[]():,.")
            low = token.lower()
            if len(low) < 4 or low in seen or low in _GENERIC_TERMS:
                continue
            if not any(c.isalpha() for c in token):
                continue
            seen.add(low)
            terms.append(token)
            if len(terms) >= limit:
                return terms
    return terms


def merge_plan_terms(plan: LogQueryPlan, extra: list[str]) -> LogQueryPlan:
    if not extra:
        return plan
    existing = {t.lower() for t in plan.terms}
    merged = list(plan.terms)
    for t in extra:
        if t.lower() not in existing:
            merged.append(t)
            existing.add(t.lower())
    return replace(plan, terms=merged[:12])
