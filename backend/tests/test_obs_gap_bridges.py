"""Golden / gap-bridge tests for freshness, clarify, portable aggs helpers."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from app.work.observability.live_policy import (
    digests_are_fresh,
    prefer_memory,
    wants_now_freshness,
)
from app.work.observability.vague_policy import apply_binding_defaults, is_vague_log_plan
from app.work.recall.log_query import LogQueryPlan, build_log_query_plan


def test_broken_now_wants_freshness() -> None:
    assert wants_now_freshness("production is down right now") is True
    assert wants_now_freshness("explain the checkout architecture") is False


def test_prefer_memory_skipped_when_broken_now() -> None:
    plan = LogQueryPlan(mode="search", time_gte="now-24h", terms=["error"])
    hits = [
        {
            "metadata": {
                "count": 10,
                "last_seen": datetime.now(UTC).isoformat(),
            }
        }
    ] * 3
    assert prefer_memory(plan, conclusions=[], digest_hits=hits, query="ok") is True
    assert (
        prefer_memory(
            plan, conclusions=[], digest_hits=hits, query="the app is broken"
        )
        is False
    )


def test_prefer_memory_skipped_when_digests_stale() -> None:
    plan = LogQueryPlan(mode="search", time_gte="now-24h", terms=["error"])
    old = (datetime.now(UTC) - timedelta(hours=48)).isoformat()
    hits = [{"metadata": {"count": 5, "last_seen": old}}] * 3
    assert digests_are_fresh(hits) is False
    assert prefer_memory(plan, conclusions=[], digest_hits=hits) is False


def test_vague_no_defaults_needs_clarify() -> None:
    plan = build_log_query_plan("Something's broken, check the logs")
    assert is_vague_log_plan(plan) is True
    binding = SimpleNamespace(external_meta_json={})  # no default_service
    out, trace = apply_binding_defaults(plan, [binding], query="Something's broken")
    assert out.services == []
    assert trace["needs_clarify"] is True
    # Soft only — must not block live chat/MCP fan-out.
    assert trace["clarify_blocks_live"] is False
    assert trace["clarifying_question"]
    assert trace["now_freshness"] is True
    assert out.time_gte == "now-2h"


def test_currently_alone_not_freshness() -> None:
    assert wants_now_freshness("currently explaining the architecture") is False
    assert wants_now_freshness("currently down in production") is True


def test_resolve_field_map_against_catalog() -> None:
    from app.work.observability.field_resolve import resolve_field_map

    fmap, warnings = resolve_field_map(
        {"service_field": "service.name", "status_field": "http.response.status_code"},
        ["service", "status", "message", "@timestamp"],
    )
    assert fmap["service_field"] == "service"
    assert fmap["status_field"] == "status"
    assert any("service_field" in w for w in warnings)


def test_incident_join_correlation() -> None:
    from app.work.observability.incident_join import build_incident_join

    join = build_incident_join(
        log_events=[
            {
                "service": "checkout",
                "trace_id": "abc-123",
                "route": "/api/pay",
            }
        ],
        alerts=[{"labels": {"service": "checkout"}, "annotations": "trace abc-123"}],
        live_metrics=[{"metric": "http_errors", "service": "checkout"}],
        query_plan={"time_gte": "now-2h", "correlation_ids": ["abc-123"]},
    )
    assert join["joined"] is True
    assert "abc-123" in join["correlation_ids"]
    assert join["matched_alerts"]


def test_vague_with_default_service_no_clarify() -> None:
    plan = build_log_query_plan("check the logs for errors")
    binding = SimpleNamespace(
        external_meta_json={
            "default_service": "checkout",
            "service_map": {"checkout": {"index": "logs-c", "default_paths": ["svc/c"]}},
        }
    )
    out, trace = apply_binding_defaults(plan, [binding], query="check the logs")
    assert out.services == []  # discovery — not hard-filtered
    assert trace["discover_service"] is True
    assert trace["needs_clarify"] is False
    assert trace["default_paths"]


def test_golden_checkout_timeout_not_vague() -> None:
    plan = build_log_query_plan("checkout service timeout last hour")
    assert is_vague_log_plan(plan) is False
    assert prefer_memory(
        plan, conclusions=[], digest_hits=[{}] * 5, query="checkout timeout last hour"
    ) is False  # short window → live


def test_golden_something_broken_with_defaults() -> None:
    """Vague + defaults → discover (empty services), no clarify, paths ready."""
    q = "Something's broken"
    plan = build_log_query_plan(q)
    binding = SimpleNamespace(
        external_meta_json={
            "default_service": "checkout",
            "service_map": {
                "checkout": {
                    "index": "logs-checkout",
                    "default_paths": ["services/checkout"],
                }
            },
        }
    )
    out, trace = apply_binding_defaults(plan, [binding], query=q)
    assert out.services == []
    assert trace["needs_clarify"] is False
    assert trace["service_from_default"] is True
    assert trace["discover_service"] is True
    assert "services/checkout" in trace["default_paths"]
    assert out.prefer_aggregations is True


def test_resolve_narrow_target_conflict() -> None:
    from app.work.observability.vague_policy import resolve_narrow_target

    target, extra = resolve_narrow_target(top_svc="payments", held_default="checkout")
    assert target == "payments"
    assert extra["default_service_conflict"]["observed"] == "payments"
    target2, extra2 = resolve_narrow_target(top_svc=None, held_default="checkout")
    assert target2 == "checkout"
    assert not extra2


def test_prefer_aggregatable_keyword_upgrade() -> None:
    from app.work.observability.field_resolve import (
        prefer_aggregatable_name,
        resolve_field_map,
    )

    meta = [
        {"name": "service.name", "type": "text", "aggregatable": False, "has_keyword_subfield": True},
        {"name": "service.name.keyword", "type": "keyword", "aggregatable": True},
        {"name": "status", "type": "keyword", "aggregatable": True},
    ]
    assert prefer_aggregatable_name("service.name", meta) == "service.name.keyword"
    fmap, warnings = resolve_field_map(
        {"service_field": "service.name", "status_field": "status"},
        [m["name"] for m in meta],
        field_meta=meta,
    )
    assert fmap["service_field"] == "service.name.keyword"
    assert any("aggregatable" in w for w in warnings)


def test_trace_timeline_orders_by_timestamp() -> None:
    from app.work.observability.trace_timeline import build_trace_timeline

    timeline = build_trace_timeline(
        [
            {
                "metadata": {
                    "timestamp": "2024-01-01T12:00:02Z",
                    "trace_id": "abc",
                    "service": "checkout",
                    "message": "second",
                }
            },
            {
                "metadata": {
                    "timestamp": "2024-01-01T12:00:01Z",
                    "trace_id": "abc",
                    "service": "payments",
                    "message": "first",
                }
            },
        ],
        correlation_ids=["abc"],
    )
    assert timeline["present"] is True
    assert timeline["event_count"] == 2
    assert timeline["events"][0]["service"] == "payments"
    assert "span tree" in timeline["note"].lower()


def test_route_map_paths_rank_above_logger() -> None:
    from app.work.recall.log_code_seed import extract_paths_from_log_hits

    paths = extract_paths_from_log_hits(
        [
            {
                "kind": "log",
                "metadata": {
                    "service": "checkout",
                    "route": "/api/pay",
                    "logger": "checkout.util.helpers",
                    "exception_type": "TimeoutError",
                },
            }
        ],
        service_map={
            "checkout": {
                "default_paths": ["services/checkout"],
                "route_map": {"/api/pay": "services/checkout/pay.py"},
            }
        },
    )
    assert paths[0] == "services/checkout/pay.py"
    assert "services/checkout" in paths


def test_extract_exception_types() -> None:
    from app.work.recall.log_code_seed import extract_exception_types

    assert extract_exception_types(
        [{"metadata": {"exception_type": "java.util.concurrent.TimeoutException"}}]
    ) == ["TimeoutException"]
