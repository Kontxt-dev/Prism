"""Join log cards with metrics/alerts and correlation ids into one incident view."""

from __future__ import annotations

from typing import Any


def build_incident_join(
    *,
    log_events: list[dict[str, Any]],
    alerts: list[Any],
    live_metrics: list[Any],
    query_plan: dict[str, Any] | None = None,
) -> dict[str, Any]:
    plan = query_plan or {}
    log_svcs = sorted(
        {str(e.get("service")).lower() for e in log_events if e.get("service")}
    )
    corr_ids = sorted(
        {
            str(v)
            for e in log_events
            for v in (e.get("trace_id"), e.get("request_id"))
            if v
        }
        | {str(c) for c in (plan.get("correlation_ids") or []) if c}
    )
    routes = sorted({str(e.get("route")) for e in log_events if e.get("route")})
    time_gte = plan.get("time_gte")
    time_lte = plan.get("time_lte") or "now"

    matched_alerts: list[dict[str, Any]] = []
    for alert in alerts:
        blob = str(alert).lower()
        score = 0
        reasons: list[str] = []
        if any(s in blob for s in log_svcs):
            score += 2
            reasons.append("service")
        if any(c.lower() in blob for c in corr_ids):
            score += 3
            reasons.append("correlation")
        if any(r.lower() in blob for r in routes if len(r) > 2):
            score += 1
            reasons.append("route")
        if score <= 0:
            continue
        item = dict(alert) if isinstance(alert, dict) else {"raw": alert}
        item["_join_score"] = score
        item["_join_reasons"] = reasons
        matched_alerts.append(item)
    matched_alerts.sort(key=lambda a: int(a.get("_join_score") or 0), reverse=True)

    matched_live: list[dict[str, Any]] = []
    for series in live_metrics:
        blob = str(series).lower()
        if log_svcs and any(s in blob for s in log_svcs):
            matched_live.append(series if isinstance(series, dict) else {"raw": series})
        elif corr_ids and any(c.lower() in blob for c in corr_ids):
            matched_live.append(series if isinstance(series, dict) else {"raw": series})
        elif not log_svcs and not corr_ids:
            matched_live.append(series if isinstance(series, dict) else {"raw": series})

    return {
        "log_services": log_svcs,
        "correlation_ids": corr_ids[:8],
        "routes": routes[:8],
        "time_gte": time_gte,
        "time_lte": time_lte,
        "matched_alerts": matched_alerts[:5],
        "matched_metrics": matched_live[:4],
        "joined": bool(matched_alerts or (matched_live and (log_svcs or corr_ids))),
        "correlation": {
            "ids": corr_ids[:8],
            "present": bool(corr_ids),
        },
    }
