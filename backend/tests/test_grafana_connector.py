"""Grafana connector — webhook routing + credential helpers."""

from __future__ import annotations

from uuid import uuid4

import pytest

from app.services.grafana_service import GrafanaService, _is_prometheus_ds_uid
from app.services.grafana_webhook import GrafanaWebhookHandler


class _FakeOAuth:
    pass


def test_grafana_summarize_query_range():
    payload = {
        "status": "success",
        "data": {
            "resultType": "matrix",
            "result": [
                {
                    "metric": {"job": "api"},
                    "values": [[1, "0.1"], [2, "0.25"]],
                }
            ],
        },
    }
    summary = GrafanaService.summarize_query_range(payload, label="latency_p95:http")
    assert summary["label"] == "latency_p95:http"
    assert summary["series_count"] == 1
    assert summary["series"][0]["last"] == pytest.approx(0.25)
    assert summary["series"][0]["min"] == pytest.approx(0.1)
    assert summary["series"][0]["max"] == pytest.approx(0.25)
    assert summary["series"][0]["delta"] == pytest.approx(0.15)
    assert summary["last"] == pytest.approx(0.25)


def test_grafana_promql_for_query_picks_latency_from_catalog():
    svc = GrafanaService(_FakeOAuth())  # type: ignore[arg-type]
    probes = svc._promql_for_query(
        "why is p95 latency high?",
        metric_names=["http_request_duration_seconds_bucket", "http_requests_total"],
        label_names=["le", "handler", "status"],
    )
    assert any(name.startswith("latency_p95:") for name, _ in probes)


def test_grafana_promql_by_route_latency_uses_handler_label():
    svc = GrafanaService(_FakeOAuth())  # type: ignore[arg-type]
    q = "Which HTTP route/handler currently has the highest p95 latency?"
    probes = svc._promql_for_query(
        q,
        metric_names=["http_request_duration_seconds_bucket"],
        label_names=["le", "handler", "path", "status"],
    )
    labels = [p[0] for p in probes]
    assert any(name.startswith("latency_p95_by_handler:") for name in labels)
    by_route = next(expr for name, expr in probes if name.startswith("latency_p95_by_handler:"))
    assert "histogram_quantile(0.95" in by_route
    assert "by (le, handler)" in by_route


def test_extract_and_match_panel_queries():
    dash = {
        "dashboard": {
            "uid": "http",
            "title": "HTTP",
            "panels": [
                {
                    "title": "P95 latency by handler",
                    "targets": [
                        {
                            "expr": (
                                "histogram_quantile(0.95, "
                                "sum(rate(http_request_duration_seconds_bucket[5m])) "
                                "by (le, handler))"
                            ),
                            "datasource": {"type": "prometheus"},
                        }
                    ],
                },
                {
                    "title": "CPU",
                    "targets": [
                        {
                            "expr": "avg(rate(process_cpu_seconds_total[5m]))",
                            "datasource": {"type": "prometheus"},
                        }
                    ],
                },
            ],
        }
    }
    panels = GrafanaService.extract_panel_queries(dash)
    assert len(panels) == 2
    assert panels[0]["title"] == "P95 latency by handler"
    matched = GrafanaService.match_panel_queries(
        "which handler has the highest p95 latency?",
        panels,
        limit=2,
    )
    assert matched
    assert "handler" in matched[0]["expr"]
    assert "histogram_quantile" in matched[0]["expr"]


def test_summarize_query_range_sorts_highest_last_first():
    payload = {
        "status": "success",
        "data": {
            "resultType": "matrix",
            "result": [
                {"metric": {"handler": "/slow"}, "values": [[1, "0.9"]]},
                {"metric": {"handler": "/fast"}, "values": [[1, "0.1"]]},
                {"metric": {"handler": "/mid"}, "values": [[1, "0.4"]]},
            ],
        },
    }
    summary = GrafanaService.summarize_query_range(payload, label="latency_p95_by_handler")
    handlers = [s["metric"]["handler"] for s in summary["series"]]
    assert handlers[0] == "/slow"
    assert summary["last"] == pytest.approx(0.9)


def test_grafana_promql_for_query_5xx_count_and_path():
    svc = GrafanaService(_FakeOAuth())  # type: ignore[arg-type]
    q = (
        "how many 5xx server errors have been recorded for the "
        "/api/tasks/{task_id} handler in Grafana / Prometheus?"
    )
    probes = svc._promql_for_query(
        q,
        metric_names=["http_requests_total", "process_cpu_seconds_total"],
        label_names=["handler", "path", "status"],
    )
    labels = [p[0] for p in probes]
    assert any("5xx_count_1h_by_" in name for name in labels)
    assert any(name.startswith("5xx_count_1h:") for name in labels)
    path_expr = next(expr for name, expr in probes if "5xx_count_1h_by_" in name)
    assert "handler=" in path_expr or "path=" in path_expr
    assert "increase" in path_expr
    assert 'status=~"5.."' in path_expr


def test_grafana_promql_custom_is_preferred_not_exclusive():
    svc = GrafanaService(_FakeOAuth())  # type: ignore[arg-type]
    probes = svc._promql_for_query(
        "error rate",
        custom="sum(rate(my_app_errors[5m]))",
        metric_names=["http_requests_total"],
        label_names=["status"],
    )
    assert probes[0] == ("custom", "sum(rate(my_app_errors[5m]))")
    assert len(probes) > 1


def test_grafana_promql_request_total_uses_sum_not_only_rate():
    svc = GrafanaService(_FakeOAuth())  # type: ignore[arg-type]
    q = "What is the total count of all requests recorded so far across all handlers?"
    probes = svc._promql_for_query(
        q,
        metric_names=["http_requests_total"],
        label_names=["handler", "status"],
    )
    labels = [p[0] for p in probes]
    assert any(name.startswith("request_total:") for name in labels)
    total_expr = next(expr for name, expr in probes if name.startswith("request_total:"))
    assert total_expr.startswith("sum(")
    assert "rate(" not in total_expr


def test_grafana_extract_http_path():
    assert (
        GrafanaService._extract_http_path(
            "5xx for /api/tasks/{task_id} in the last hour"
        )
        == "/api/tasks/{task_id}"
    )
    assert GrafanaService._path_matcher("/api/tasks/{task_id}") == (
        r"/api/tasks/[^/]+"
    )


def test_is_prometheus_ds_uid_rejects_alerts_placeholder():
    assert not _is_prometheus_ds_uid("alerts")
    assert not _is_prometheus_ds_uid("webhook")
    assert not _is_prometheus_ds_uid("")
    assert _is_prometheus_ds_uid("prom-abc")


def test_trim_prom_vocab_caps_and_prefers_useful_names():
    metrics = [f"scrape_thing_{i}" for i in range(50)] + [
        "http_requests_total",
        "http_request_duration_seconds_bucket",
        "process_cpu_seconds_total",
    ]
    labels = ["__name__", "job", "handler", "status", "instance"] + [
        f"label_{i}" for i in range(60)
    ]
    vocab = GrafanaService.trim_prom_vocab(metrics, labels, max_metrics=10, max_labels=8)
    assert len(vocab["metrics"]) <= 10
    assert len(vocab["labels"]) <= 8
    assert "http_requests_total" in vocab["metrics"]
    assert "handler" in vocab["labels"]
    assert "status" in vocab["labels"]


def test_grafana_resolve_datasource_uid_skips_alerts_binding():
    class _B:
        external_resource_id = "alerts"

    uid = GrafanaService._resolve_datasource_uid(
        _B(), {"datasource_uid": "alerts", "prometheus_uid": "real-prom"}
    )
    assert uid == "real-prom"
    uid2 = GrafanaService._resolve_datasource_uid(_B(), {"datasource_uid": "alerts"})
    assert uid2 == ""


def test_grafana_verify_signature_bearer(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "grafana_webhook_secret", "s3cret")
    handler = GrafanaWebhookHandler(session=None)  # type: ignore[arg-type]
    assert handler.verify_signature("Bearer s3cret")
    assert handler.verify_signature("bearer Bearer s3cret")
    assert not handler.verify_signature("Bearer wrong")
    assert not handler.verify_signature(None)


def test_grafana_status_requires_oauth_row(monkeypatch):
    import asyncio
    from uuid import uuid4

    from app.config import settings

    class _OAuth:
        async def get_by_provider(self, user_id, provider):
            return None

    monkeypatch.setattr(settings, "grafana_webhook_secret", "s3cret")
    svc = GrafanaService(_OAuth())  # type: ignore[arg-type]
    st = asyncio.run(svc.status(uuid4()))
    assert st["connected"] is False
    assert st["webhook_configured"] is True
    assert st["mode"] is None
    assert st["live_query_capable"] is False


def test_grafana_labels_extract_common_and_alert():
    handler = GrafanaWebhookHandler(session=None)  # type: ignore[arg-type]
    labels = handler._labels(
        {
            "commonLabels": {"prism_project_id": str(uuid4()), "severity": "critical"},
            "alerts": [{"labels": {"service": "tasks-api"}}],
        }
    )
    assert "prism_project_id" in labels
    assert labels["service"] == "tasks-api"
    assert labels["severity"] == "critical"


def test_grafana_summarize_skips_nan_and_reads_instant_vector():
    range_payload = {
        "status": "success",
        "data": {
            "resultType": "matrix",
            "result": [
                {
                    "metric": {"handler": "/api/tasks/{task_id}"},
                    "values": [[1, "NaN"], [2, "NaN"]],
                },
                {
                    "metric": {"handler": "/metrics"},
                    "values": [[1, "0.01"], [2, "0.09"]],
                },
            ],
        },
    }
    summary = GrafanaService.summarize_query_range(range_payload, label="p95")
    assert summary["series_count"] == 1
    assert summary["series"][0]["metric"]["handler"] == "/metrics"
    assert summary["last"] == pytest.approx(0.09)

    instant = {
        "status": "success",
        "data": {
            "resultType": "vector",
            "result": [
                {"metric": {"handler": "/metrics"}, "value": [1, "0.095"]},
                {"metric": {"handler": "/api/tasks/{task_id}"}, "value": [1, "NaN"]},
            ],
        },
    }
    inst = GrafanaService.summarize_query_range(instant, label="p95_now")
    assert inst["series_count"] == 1
    assert inst["last"] == pytest.approx(0.095)


def test_grafana_widen_rate_window():
    expr = (
        "histogram_quantile(0.95, sum(rate(http_request_duration_seconds_bucket[1m])) "
        "by (le, handler))"
    )
    wide = GrafanaService._widen_rate_window(expr)
    assert "[5m]" in wide
    assert "[1m]" not in wide


def test_grafana_wants_dashboard_inventory():
    q = (
        "Which dashboard is provisioned in Grafana, what is its title and UID, "
        "and what panels are included in it?"
    )
    assert GrafanaService.wants_dashboard_inventory(q) is True
    assert GrafanaService.wants_dashboard_inventory("what is p95 latency?") is False
    assert GrafanaService.wants_dashboard_inventory("show grafana error rate") is False
    # Bare "uid" inside /api/datasources/uid/.../health must NOT be treated as inventory.
    health_q = (
        "Can you verify the health status of the Prometheus datasource in Grafana "
        "by querying the Grafana API endpoint /api/datasources/uid/Prometheus/health?"
    )
    assert GrafanaService.wants_dashboard_inventory(health_q) is False
    assert GrafanaService.wants_datasource_health(health_q) is True
    assert (
        GrafanaService.extract_datasource_uid_from_query(health_q) == "Prometheus"
    )


def test_grafana_metrics_bundle_status_dashboard_digest():
    status = GrafanaService.metrics_bundle_status(
        {
            "live_metrics": [],
            "alerts": [],
            "dashboards": [{"uid": "fastapi-observability", "title": "FastAPI Observability"}],
            "panel_queries": [{"title": "Request Rate", "expr": "sum(rate(http_requests_total[1m]))"}],
        }
    )
    assert status == "dashboard_digest"
