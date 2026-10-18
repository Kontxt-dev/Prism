"""APM-lite: correlation-id timeline from log events (not a Jaeger/OTel span tree)."""

from __future__ import annotations

from typing import Any


def build_trace_timeline(
    log_hits: list[dict[str, Any]],
    *,
    correlation_ids: list[str] | None = None,
    limit: int = 12,
) -> dict[str, Any]:
    """Order log cards that share a request/trace id into a simple timeline.

    This is deliberately not distributed tracing — no parent/child spans,
    no service graph. It surfaces joinable events for RCA grounding.
    """
    wanted = {str(c).strip() for c in (correlation_ids or []) if c}
    events: list[dict[str, Any]] = []

    for hit in log_hits:
        if not isinstance(hit, dict):
            continue
        meta = hit.get("metadata") if isinstance(hit.get("metadata"), dict) else {}
        tid = meta.get("trace_id") or hit.get("trace_id")
        rid = meta.get("request_id") or hit.get("request_id")
        corr = str(tid or rid or "").strip()
        if wanted and corr and corr not in wanted:
            # Also accept if any wanted id appears in the blob.
            blob = " ".join(
                str(p)
                for p in (
                    tid,
                    rid,
                    hit.get("chunk_text"),
                    hit.get("message"),
                    meta.get("message"),
                )
                if p
            )
            if not any(w in blob for w in wanted):
                continue
        elif wanted and not corr:
            blob = " ".join(
                str(p)
                for p in (hit.get("chunk_text"), hit.get("message"), meta.get("message"))
                if p
            )
            if not any(w in blob for w in wanted):
                continue
        elif not wanted and not corr:
            continue

        ts = str(
            meta.get("timestamp")
            or hit.get("timestamp")
            or meta.get("last_seen")
            or ""
        )
        events.append(
            {
                "timestamp": ts or None,
                "service": meta.get("service") or hit.get("service"),
                "route": meta.get("route") or hit.get("route"),
                "status_code": meta.get("status_code") or hit.get("status_code"),
                "exception_type": meta.get("exception_type") or hit.get("exception_type"),
                "level": meta.get("level") or hit.get("level"),
                "message": (
                    str(meta.get("message") or hit.get("message") or hit.get("summary") or "")[
                        :160
                    ]
                    or None
                ),
                "trace_id": tid,
                "request_id": rid,
                "external_url": meta.get("external_url") or hit.get("external_url"),
                "top_file": meta.get("top_file") or hit.get("top_file"),
            }
        )

    events.sort(key=lambda e: str(e.get("timestamp") or ""))
    events = events[: max(1, limit)]
    services = sorted(
        {str(e["service"]) for e in events if e.get("service")}
    )
    ids = sorted(
        {
            str(v)
            for e in events
            for v in (e.get("trace_id"), e.get("request_id"))
            if v
        }
        | wanted
    )
    return {
        "kind": "trace_timeline",
        "correlation_ids": ids[:8],
        "present": bool(events),
        "event_count": len(events),
        "services": services[:8],
        "events": events,
        "note": (
            "Log-derived timeline from correlation ids — not an OTel/Jaeger span tree."
        ),
    }
