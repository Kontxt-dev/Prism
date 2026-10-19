"""Single live-vs-memory policy for observability retrieval.

Policy (keep this table in sync with prefer_live / prefer_memory):

| Situation                                      | Behavior                          |
|------------------------------------------------|-----------------------------------|
| mode == investigate / correlation ids / time pin | Always live                     |
| Strong time window (last N min/hour) in plan   | Always live                       |
| "broken/down/outage/right now" cues            | Always live                       |
| Digests all older than DIGEST_FRESH_HOURS      | Skip memory-first → live          |
| ≥1 conclusion + ≥1 digest for service          | Memory first (no live)            |
| Active alert-warm incident + ≥1 fresh digest   | Memory first (soft)               |
| ≥3 digests, no investigate                     | Memory first                      |
| Connector down                                 | Digests only (stale_cache)        |
| Otherwise                                      | Live + warm digests               |
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import Any

from app.work.recall.log_query import LogQueryPlan

# Digests kept per project/provider in cache fan-in.
DIGEST_RECALL_CAP = 20
# Hard cap on signature digests persisted per sync/warm.
DIGEST_STORE_CAP = 40
# Memory-first requires at least one digest newer than this.
DIGEST_FRESH_HOURS = 6

_NOW_FRESH_RE = re.compile(
    r"\b("
    r"broken|down|outage|offline|unavailable|right\s+now|"
    r"currently\s+(?:broken|down|failing|unavailable|erroring|on\s+fire)|"
    r"pages?|paging|sev(?:erity)?\s*[12]|prod(?:uction)?\s+is|"
    r"melting|on\s+fire|incident\s+now"
    r")\b",
    re.I,
)


def prefer_live(plan: LogQueryPlan) -> bool:
    """True when runtime freshness is required — never skip live for these."""
    if plan.mode == "investigate":
        return True
    if plan.correlation_ids:
        return True
    if plan.time_pin:
        return True
    # Explicit short windows imply "what's happening now".
    gte = (plan.time_gte or "").lower()
    if gte.startswith("now-") and any(
        gte.endswith(suf) for suf in ("m", "h")
    ):
        # now-24h / now-7d are default-ish; treat ≤2h as freshness-critical.
        try:
            if gte.endswith("m"):
                return True
            num = int(gte.removeprefix("now-").rstrip("h"))
            if num <= 2:
                return True
        except ValueError:
            pass
    return False


def wants_now_freshness(query: str | None) -> bool:
    """User language implies the incident is happening now — prefer live."""
    return bool(_NOW_FRESH_RE.search(query or ""))


def _parse_iso(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt


def digests_are_fresh(
    digest_hits: list[dict[str, Any]],
    *,
    max_age_hours: int = DIGEST_FRESH_HOURS,
) -> bool:
    """True if at least one digest last_seen is within the freshness window."""
    if not digest_hits:
        return False
    cutoff = datetime.now(UTC) - timedelta(hours=max(1, max_age_hours))
    saw_timestamp = False
    for hit in digest_hits:
        meta = hit.get("metadata") if isinstance(hit.get("metadata"), dict) else {}
        ts = _parse_iso(
            meta.get("last_seen") or meta.get("timestamp") or hit.get("timestamp")
        )
        if ts is None:
            continue
        saw_timestamp = True
        if ts >= cutoff:
            return True
    # No usable timestamps (or all too old) → do not trust memory-first.
    _ = saw_timestamp
    return False


def prefer_memory(
    plan: LogQueryPlan,
    *,
    conclusions: list[dict[str, Any]],
    digest_hits: list[dict[str, Any]],
    query: str | None = None,
    active_incident: dict[str, Any] | None = None,
) -> bool:
    """True when digests + conclusions are enough — skip live fan-out."""
    from app.work.recall.log_events import is_hollow_placeholder_hit

    if prefer_live(plan):
        return False
    if wants_now_freshness(query):
        return False
    # Hollow ``log event`` placeholders must never satisfy memory-first (≥3 rule).
    usable = [h for h in digest_hits if not is_hollow_placeholder_hit(h)]
    if digest_hits and not usable:
        return False
    digest_hits = usable
    if digest_hits and not digests_are_fresh(digest_hits):
        return False
    # Method-shaped asks: do not memory-first on digests that never mention DELETE/PUT.
    if getattr(plan, "http_methods", None):
        from app.work.observability.error_digest import digests_cover_plan

        if digest_hits and not digests_cover_plan(digest_hits, plan):
            return False
    if len(conclusions) >= 1 and len(digest_hits) >= 1:
        return True
    # Alert-warmed digests: soft memory-first when incident matches the ask.
    if active_incident and len(digest_hits) >= 1 and digests_are_fresh(digest_hits):
        inc_svc = str(active_incident.get("service") or "").lower()
        plan_svcs = {s.lower() for s in (plan.services or [])}
        if not plan_svcs or (inc_svc and inc_svc in plan_svcs):
            return True
    if len(digest_hits) >= 3:
        return True
    return False


def memory_status() -> str:
    """Status string for memory-first responses (not stale_cache)."""
    return "memory"


def freshness_time_gte() -> str:
    """Default short window when 'broken now' cues force live."""
    return "now-2h"
