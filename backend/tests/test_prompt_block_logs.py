"""Chat/MCP context block must surface runtime log evidence."""

from __future__ import annotations

from app.context.prompt_block import format_context_block


def test_format_context_block_includes_runtime_log_events() -> None:
    block = format_context_block(
        {
            "project_name": "task-api",
            "query_class": "identifier",
            "confidence": 0.55,
            "symbols": [
                {
                    "qualified_name": "update_task",
                    "file_path": "main.py",
                    "lines": "183-185",
                    "summary": "update handler",
                    "code": "def update_task():\n    pass",
                }
            ],
            "log_events": [
                {
                    "provider": "elasticsearch",
                    "source": "live",
                    "level": "error",
                    "service": "task-api",
                    "title": "ValidationError on PUT /tasks/{id}",
                    "message": "title cannot be empty",
                    "status_code": "422",
                    "route": "/tasks/{id}",
                    "exception_type": "ValidationError",
                }
            ],
            "pack": {},
            "warnings": [],
        }
    )
    assert "RUNTIME EVIDENCE" in block
    assert "title cannot be empty" in block
    assert "elasticsearch" in block
    header = block.split("[Prism context", 1)[1].split("]", 1)[0]
    assert "logs" in header
    assert "incident" in header
    assert "update_task" in block
    assert "lead with the matching live/memory" in block
    # Logs must appear before primary code evidence so answers lead with the cause.
    assert block.index("RUNTIME EVIDENCE") < block.index("PRIMARY EVIDENCE")


def test_format_context_block_logs_only_still_renders() -> None:
    """Do not drop the whole block when only log cards are present."""
    block = format_context_block(
        {
            "log_events": [
                {
                    "provider": "elasticsearch",
                    "source": "memory",
                    "level": "error",
                    "service": "checkout",
                    "title": "TimeoutError",
                    "message": "payment timed out",
                }
            ],
            "pack": {},
        }
    )
    assert block
    assert "RUNTIME EVIDENCE" in block
    assert "payment timed out" in block
    assert "do not catalog every validation branch" in block.lower() or "equal alternatives" in block


def test_format_context_block_reads_pack_runtime_evidence() -> None:
    block = format_context_block(
        {
            "symbols": [
                {
                    "qualified_name": "foo",
                    "file_path": "a.py",
                    "lines": "1-2",
                }
            ],
            "pack": {
                "runtime_evidence": {
                    "section": "runtime_evidence",
                    "log_events": [
                        {
                            "provider": "splunk",
                            "source": "live",
                            "level": "ERROR",
                            "service": "api",
                            "title": "boom",
                            "message": "null pointer",
                        }
                    ],
                    "evidence_quality": {"strong": 0, "moderate": 0, "weak": 1},
                    "weak_evidence": True,
                }
            },
        }
    )
    assert "RUNTIME EVIDENCE" in block
    assert "null pointer" in block
    assert "weak" in block.lower()


def test_format_context_block_includes_live_metrics() -> None:
    block = format_context_block(
        {
            "project_name": "task-api",
            "confidence": 0.7,
            "symbols": [
                {
                    "qualified_name": "get_task",
                    "file_path": "routes/tasks.py",
                    "lines": "10-20",
                }
            ],
            "pack": {
                "metrics": {
                    "status": "live_metrics",
                    "provider": "grafana",
                    "datasource_uid": "prom-1",
                    "dashboard_url": "https://grafana.example/d/api",
                    "live_metrics": [
                        {
                            "label": "http_5xx_count_1h_by_handler",
                            "status": "success",
                            "series_count": 1,
                            "series": [
                                {
                                    "metric": {"handler": "/api/tasks/{task_id}"},
                                    "last": 12.0,
                                    "points": 60,
                                }
                            ],
                            "last": 12.0,
                        }
                    ],
                    "alerts": [],
                    "live_error": None,
                }
            },
            "warnings": [],
        }
    )
    assert "LIVE METRICS" in block
    assert "http_5xx_count_1h_by_handler" in block
    assert "last=12.0" in block
    assert "grafana.example" in block
    header = block.split("[Prism context", 1)[1].split("]", 1)[0]
    assert "metrics" in header
    assert "incident" in header
    assert "lack live monitoring" in block.lower() or "LIVE METRICS" in block
    assert block.index("LIVE METRICS") < block.index("PRIMARY EVIDENCE")


def test_format_context_block_metrics_only_still_renders() -> None:
    block = format_context_block(
        {
            "retrieval_trace": {
                "metrics": {
                    "status": "not_connected",
                    "provider": "grafana",
                    "connected": False,
                    "live_metrics": [],
                    "alerts": [],
                    "live_error": None,
                    "note": "Connect Grafana to query Prometheus.",
                }
            },
            "pack": {},
        }
    )
    assert block
    assert "LIVE METRICS" in block
    assert "not_connected" in block
    assert "Connect Grafana" in block


def test_format_context_block_metrics_from_retrieval_trace() -> None:
    block = format_context_block(
        {
            "symbols": [
                {"qualified_name": "x", "file_path": "a.py", "lines": "1-2"}
            ],
            "pack": {},
            "retrieval_trace": {
                "metrics": {
                    "status": "live_metrics",
                    "provider": "grafana",
                    "live_error": "token expired",
                    "live_metrics": [
                        {"label": "http_error_rate", "error": "HTTP 401"}
                    ],
                    "alerts": [{"title": "HighErrorRate", "status": "firing"}],
                }
            },
        }
    )
    assert "LIVE METRICS" in block
    assert "token expired" in block
    assert "HighErrorRate" in block


def test_format_context_block_datasource_health() -> None:
    block = format_context_block(
        {
            "pack": {
                "metrics": {
                    "status": "datasource_health",
                    "provider": "grafana",
                    "datasource_health": [
                        {
                            "uid": "Prometheus",
                            "http_status": 500,
                            "status": "error",
                            "message": "Unable to load datasource metadata",
                            "endpoint": "/api/datasources/uid/Prometheus/health",
                            "ok": False,
                        },
                        {
                            "uid": "PBFA97CFB590B2093",
                            "http_status": 200,
                            "status": "OK",
                            "message": "Successfully queried the Prometheus API.",
                            "endpoint": "/api/datasources/uid/PBFA97CFB590B2093/health",
                            "ok": True,
                        },
                    ],
                    "datasources": [
                        {
                            "uid": "PBFA97CFB590B2093",
                            "name": "Prometheus",
                            "type": "prometheus",
                            "url": "http://prometheus:9090",
                        }
                    ],
                    "live_metrics": [],
                    "alerts": [],
                }
            }
        }
    )
    assert "LIVE METRICS" in block
    assert "datasource health" in block
    assert "PBFA97CFB590B2093" in block
    assert "Unable to load datasource metadata" in block
    assert "do not Shell-curl" in block or "Shell-curl" in block


def test_format_context_block_ranks_handler_series() -> None:
    block = format_context_block(
        {
            "pack": {
                "metrics": {
                    "status": "live_metrics",
                    "provider": "grafana",
                    "live_metrics": [
                        {
                            "label": "latency_p95_by_handler",
                            "status": "success",
                            "series_count": 2,
                            "last": 0.095,
                            "series": [
                                {
                                    "metric": {"handler": "/metrics"},
                                    "last": 0.095,
                                },
                                {
                                    "metric": {"handler": "/api/tasks/{task_id}"},
                                    "last": 0.05,
                                },
                            ],
                        }
                    ],
                    "alerts": [],
                }
            }
        }
    )
    assert "LIVE METRICS" in block
    assert "• /metrics: last=0.095" in block
    assert "• /api/tasks/{task_id}: last=0.05" in block
    assert "do not curl" in block.lower() or "localhost:9090" in block


def test_format_context_block_dashboard_inventory_uid_and_panels() -> None:
    block = format_context_block(
        {
            "pack": {
                "metrics": {
                    "status": "dashboard_digest",
                    "provider": "grafana",
                    "dashboards": [
                        {
                            "uid": "fastapi-observability",
                            "title": "FastAPI Observability Dashboard",
                            "url": "/d/fastapi-observability",
                        }
                    ],
                    "panel_queries": [
                        {
                            "title": "Request Rate (req/s)",
                            "expr": "sum(rate(http_requests_total[1m])) by (handler, status)",
                            "dashboard_uid": "fastapi-observability",
                            "dashboard_title": "FastAPI Observability Dashboard",
                        },
                        {
                            "title": "Request Duration (p95)",
                            "expr": "histogram_quantile(0.95, sum(rate(http_request_duration_seconds_bucket[5m])) by (le))",
                            "dashboard_uid": "fastapi-observability",
                            "dashboard_title": "FastAPI Observability Dashboard",
                        },
                    ],
                    "live_metrics": [],
                    "alerts": [],
                }
            },
            "warnings": [],
        }
    )
    assert "LIVE METRICS" in block
    assert "uid=fastapi-observability" in block
    assert "FastAPI Observability Dashboard" in block
    assert "dashboard panels:" in block
    assert "Request Rate (req/s)" in block
    assert "do not open grafana" in block.lower() or "grafana/*.json" in block
    assert "PRIMARY EVIDENCE" not in block  # metrics-only is enough


def test_format_context_block_matched_panels() -> None:
    block = format_context_block(
        {
            "pack": {
                "metrics": {
                    "status": "live_metrics",
                    "provider": "grafana",
                    "matched_panels": [
                        {
                            "title": "P95 by handler",
                            "expr": (
                                "histogram_quantile(0.95, "
                                "sum(rate(http_request_duration_seconds_bucket[5m])) "
                                "by (le, handler))"
                            ),
                        }
                    ],
                    "live_metrics": [
                        {
                            "label": "panel:P95 by handler",
                            "status": "success",
                            "series_count": 2,
                            "series": [
                                {
                                    "metric": {"handler": "/api/slow"},
                                    "last": 0.42,
                                    "points": 10,
                                }
                            ],
                            "last": 0.42,
                        }
                    ],
                    "alerts": [],
                }
            },
            "warnings": [],
        }
    )
    assert "LIVE METRICS" in block
    assert "matched dashboard panels" in block
    assert "P95 by handler" in block
    assert "by (le, handler)" in block
