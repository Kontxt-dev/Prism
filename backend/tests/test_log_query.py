"""Structured LogQueryPlan parsing for ES/Splunk EventResolver."""

from __future__ import annotations

from app.intelligence.query_intent import plan_intent_heuristic
from app.intelligence.query_planner import plan_retrieval
from app.work.recall.log_query import build_log_query_plan, detect_wants_metrics, parse_time_gte


def test_parse_fifteen_minutes() -> None:
    assert parse_time_gte("timeouts in the last 15 minutes") == "now-15m"
    assert parse_time_gte("errors past 30m") == "now-30m"


def test_payment_timeout_search_plan() -> None:
    plan = build_log_query_plan(
        "Show every timeout from the payment service in the last 15 minutes"
    )
    assert plan.time_gte == "now-15m"
    assert "payment" in plan.services
    assert any("timeout" in t.lower() for t in plan.terms)
    assert plan.mode == "search"
    assert plan.prefer_aggregations is True
    assert plan.wants_logs is True


def test_investigate_at_time_with_customer() -> None:
    plan = build_log_query_plan(
        "Why did this customer's request fail at 14:32? customer:acme-42"
    )
    assert plan.mode == "investigate"
    assert plan.time_pin == "14:32"
    assert "acme-42" in plan.correlation_ids


def test_metrics_only_skips_logs() -> None:
    plan = build_log_query_plan(
        "Has API latency increased, and is CPU usage also rising?"
    )
    assert plan.wants_metrics is True
    assert plan.wants_logs is False
    assert detect_wants_metrics(
        "Has API latency increased, and is CPU usage also rising?"
    )


def test_intent_metrics_does_not_run_event_resolver() -> None:
    intent = plan_intent_heuristic(
        "Has API latency increased, and is CPU usage also rising?",
        has_es_binding=True,
    )
    assert intent.needs_metrics is True
    assert intent.needs_logs is False
    plan = plan_retrieval(
        "Has API latency increased, and is CPU usage also rising?",
        intent=intent,
    )
    assert plan.run_event_resolver is False


def test_debug_still_needs_logs() -> None:
    intent = plan_intent_heuristic(
        "Why I am not able to update a task?",
        has_es_binding=True,
    )
    assert intent.needs_logs is True
    assert intent.needs_metrics is False


def test_error_rate_wants_metrics() -> None:
    intent = plan_intent_heuristic("what is our error rate right now?")
    assert intent.needs_metrics is True


def test_debug_with_grafana_binding_soft_enables_metrics() -> None:
    intent = plan_intent_heuristic(
        "Why I am not able to update a task?",
        has_es_binding=True,
        has_metrics_binding=True,
    )
    assert intent.needs_logs is True
    assert intent.needs_metrics is True


def test_request_total_across_handlers_wants_metrics() -> None:
    q = "What is the total count of all requests recorded so far across all handlers?"
    intent = plan_intent_heuristic(q)
    assert intent.needs_metrics is True
    # Must not pull ES just because we mentioned "recorded".
    assert intent.needs_logs is False


def test_code_handler_count_does_not_want_metrics() -> None:
    """Don't treat 'how many handlers in the router' as Prometheus."""
    intent = plan_intent_heuristic(
        "How many handlers does the router register in this codebase?"
    )
    assert intent.needs_metrics is False


def test_http_requests_total_name_wants_metrics() -> None:
    intent = plan_intent_heuristic("what is the current value of http_requests_total?")
    assert intent.needs_metrics is True


def test_which_handler_slowest_wants_metrics() -> None:
    intent = plan_intent_heuristic(
        "Which HTTP route/handler currently has the highest p95 latency?"
    )
    assert intent.needs_metrics is True
    assert detect_wants_metrics(
        "Which handler is the slowest right now?"
    ) is True
