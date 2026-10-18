"""Grafana connector — webhook routing + credential helpers."""

from __future__ import annotations

from uuid import uuid4

import pytest

from app.services.grafana_service import GrafanaService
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
    summary = GrafanaService.summarize_query_range(payload, label="http_latency_p95")
    assert summary["label"] == "http_latency_p95"
    assert summary["series_count"] == 1
    assert summary["series"][0]["last"] == pytest.approx(0.25)


def test_grafana_promql_for_query_picks_latency():
    svc = GrafanaService(_FakeOAuth())  # type: ignore[arg-type]
    probes = svc._promql_for_query("why is p95 latency high?")
    assert probes[0][0] == "http_latency_p95"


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
