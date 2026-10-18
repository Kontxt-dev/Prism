"""Alert webhook → active incident + digest warm (event layer)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.work.observability.alert_warm import (
    clear_active_incident,
    extract_service_from_alert,
    get_active_incident,
    is_firing_state,
    is_resolved_state,
    set_active_incident,
)
from app.work.observability.live_policy import prefer_memory
from app.work.recall.log_query import LogQueryPlan


def test_extract_service_from_labels_and_payload() -> None:
    assert (
        extract_service_from_alert(labels={"service": "checkout"}, payload={})
        == "checkout"
    )
    assert (
        extract_service_from_alert(
            payload={"result": {"service": "payments"}}, labels={}
        )
        == "payments"
    )
    assert extract_service_from_alert(default="checkout") == "checkout"


def test_firing_and_resolved_states() -> None:
    assert is_firing_state("firing")
    assert is_firing_state("alerting")
    assert is_resolved_state("resolved")
    assert is_resolved_state("ok")
    assert not is_firing_state("pending")


def test_active_incident_roundtrip_and_expiry() -> None:
    meta = set_active_incident(
        {}, service="checkout", title="High error rate", provider="grafana"
    )
    assert get_active_incident(meta)["service"] == "checkout"
    expired = dict(meta)
    expired["active_incident"] = {
        **meta["active_incident"],
        "expires_at": (datetime.now(UTC) - timedelta(hours=1)).isoformat(),
    }
    assert get_active_incident(expired) is None
    cleared = clear_active_incident(meta)
    assert get_active_incident(cleared) is None


def test_prefer_memory_with_active_incident() -> None:
    plan = LogQueryPlan(mode="search", services=["checkout"], time_gte="now-24h")
    hits = [
        {
            "metadata": {
                "count": 5,
                "last_seen": datetime.now(UTC).isoformat(),
                "service": "checkout",
            }
        }
    ]
    assert (
        prefer_memory(
            plan,
            conclusions=[],
            digest_hits=hits,
            query="checkout errors",
            active_incident={"service": "checkout", "title": "alert"},
        )
        is True
    )
    # Freshness language still forces live.
    assert (
        prefer_memory(
            plan,
            conclusions=[],
            digest_hits=hits,
            query="checkout is down right now",
            active_incident={"service": "checkout"},
        )
        is False
    )


def test_non_firing_non_resolved_is_noop_state() -> None:
    assert not is_firing_state("pending")
    assert not is_resolved_state("pending")
