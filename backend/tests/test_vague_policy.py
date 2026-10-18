"""Vague log-ask policy: defaults, ranking, agg narrow."""

from __future__ import annotations

from types import SimpleNamespace

from app.work.observability.vague_policy import (
    apply_binding_defaults,
    is_vague_log_plan,
    narrow_plan_to_service,
    project_digest_terms,
    rank_digest_hits,
    top_service_from_aggregations,
)
from app.work.recall.log_query import LogQueryPlan, build_log_query_plan


def test_vague_something_broken() -> None:
    plan = build_log_query_plan("Something's broken, check the logs")
    assert is_vague_log_plan(plan) is True
    assert not plan.services


def test_not_vague_with_service_and_id() -> None:
    plan = build_log_query_plan(
        "Why is the checkout service failing request_id=abc-123 last hour?"
    )
    assert is_vague_log_plan(plan) is False


def test_prepare_vague_discovers_default_without_hard_filter() -> None:
    plan = build_log_query_plan("check the logs for errors")
    assert plan.time_gte == "now-7d"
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
    out, trace = apply_binding_defaults(plan, [binding])
    # Vague → record default, leave services empty for discovery.
    assert out.services == []
    assert out.time_gte == "now-24h"
    assert trace["default_service"] == "checkout"
    assert trace["discover_service"] is True
    assert trace["needs_clarify"] is False
    assert "services/checkout" in trace["default_paths"]
    assert out.prefer_aggregations is True


def test_prepare_specific_ask_applies_default_as_filter() -> None:
    plan = build_log_query_plan(
        "TimeoutError on /api/charge last hour looking at digests"
    )
    # Specific term + short window → not vague.
    assert is_vague_log_plan(plan) is False
    binding = SimpleNamespace(
        external_meta_json={"default_service": "checkout"}
    )
    # Strip any parsed service so default can apply.
    plan = LogQueryPlan(
        mode=plan.mode,
        terms=plan.terms,
        time_gte=plan.time_gte,
        status_codes=plan.status_codes,
        prefer_aggregations=plan.prefer_aggregations,
    )
    out, trace = apply_binding_defaults(plan, [binding])
    assert out.services == ["checkout"]
    assert trace["service_from_default"] is True
    assert trace["discover_service"] is False


def test_sole_service_map_key_as_default() -> None:
    plan = LogQueryPlan(mode="search", terms=["error", "exception"], time_gte="now-24h")
    binding = SimpleNamespace(
        external_meta_json={"service_map": {"payments": {"index": "logs-pay"}}}
    )
    out, trace = apply_binding_defaults(plan, [binding])
    assert out.services == []
    assert trace["default_service"] == "payments"
    assert trace["discover_service"] is True


def test_top_service_from_aggregations() -> None:
    aggs = [
        {"name": "by_service", "key": "checkout", "count": 80},
        {"name": "by_service", "key": "auth", "count": 20},
    ]
    assert top_service_from_aggregations(aggs) == "checkout"
    assert top_service_from_aggregations(aggs, min_share=0.9) is None


def test_rank_digest_hits_by_count_then_recency() -> None:
    hits = [
        {
            "qualified_name": "old",
            "score": 0.9,
            "metadata": {"count": 2, "last_seen": "2026-01-01T00:00:00+00:00"},
        },
        {
            "qualified_name": "hot",
            "score": 0.5,
            "metadata": {"count": 50, "last_seen": "2026-01-02T00:00:00+00:00"},
        },
        {
            "qualified_name": "mid",
            "score": 0.7,
            "metadata": {"count": 50, "last_seen": "2026-01-03T00:00:00+00:00"},
        },
    ]
    ranked = rank_digest_hits(hits)
    assert [h["qualified_name"] for h in ranked] == ["mid", "hot", "old"]


def test_project_digest_terms() -> None:
    terms = project_digest_terms(
        [
            {
                "qualified_name": "TimeoutError in checkout",
                "metadata": {"exception_type": "TimeoutError", "count": 10},
            }
        ]
    )
    assert "TimeoutError" in terms


def test_narrow_plan_to_service() -> None:
    plan = LogQueryPlan(mode="search", terms=["error"])
    narrow = narrow_plan_to_service(plan, "checkout")
    assert narrow.services == ["checkout"]
    assert narrow.prefer_aggregations is True
