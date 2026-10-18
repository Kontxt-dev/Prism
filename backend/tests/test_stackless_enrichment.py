"""Stack-less evidence enrichment + service_map code path hints."""

from __future__ import annotations

from uuid import uuid4

from app.work.observability.stackless import (
    assess_evidence_quality,
    enrich_stackless_card,
    logger_to_path_hint,
    message_fingerprint,
    path_hints_for_services,
)
from app.work.recall.log_code_seed import extract_paths_from_log_hits, seed_code_hits_from_logs
from app.work.recall.log_events import hit_to_log_event


def test_message_fingerprint_collapses_noise() -> None:
    a = message_fingerprint(
        "ERROR checkout: failed for user 99122 on node ip-10-0-1-4"
    )
    b = message_fingerprint(
        "ERROR checkout: failed for user 44011 on node ip-10-0-1-9"
    )
    assert a == b
    assert "<host>" in a
    assert "<n>" in a


def test_evidence_quality_strong_with_stack() -> None:
    assert (
        assess_evidence_quality(
            {
                "stack_preview": 'File "pay.py", line 1',
                "top_file": "pay.py",
                "message": "payment timed out waiting for gateway",
            }
        )
        == "strong"
    )


def test_evidence_quality_moderate_route_status() -> None:
    assert (
        assess_evidence_quality(
            {"route": "/api/checkout", "status_code": "504", "message": "timeout"}
        )
        == "moderate"
    )


def test_evidence_quality_weak_plain_noise() -> None:
    assert assess_evidence_quality({"message": "fail"}) == "weak"


def test_enrich_logger_to_top_file() -> None:
    card = enrich_stackless_card(
        {
            "message": "payment failed",
            "logger": "checkout.payment.ChargeService",
            "service": "checkout",
        }
    )
    assert card["evidence_quality"] in {"moderate", "weak", "strong"}
    assert card.get("top_file") == "checkout/payment"
    assert logger_to_path_hint("checkout.payment.ChargeService") == "checkout/payment"


def test_path_hints_from_service_map() -> None:
    hints = path_hints_for_services(
        {
            "checkout": {
                "index": "logs-checkout",
                "default_paths": ["services/checkout"],
                "route_map": {"/api/pay": "services/checkout/pay.py"},
            }
        },
        services=["checkout"],
        routes=["/api/pay"],
    )
    assert "services/checkout" in hints
    assert "services/checkout/pay.py" in hints


def test_hit_to_log_event_marks_quality() -> None:
    card = hit_to_log_event(
        {
            "kind": "log",
            "file_path": "elasticsearch-log",
            "qualified_name": "boom in checkout",
            "chunk_text": "Message: boom\nRoute: /checkout\nStatus: 500",
            "source": "live",
            "metadata": {
                "provider": "elasticsearch",
                "service": "checkout",
                "route": "/checkout",
                "status_code": "500",
            },
        }
    )
    assert card["evidence_quality"] in {"moderate", "strong"}
    assert card["route"] == "/checkout"


def test_seed_uses_service_map_when_no_stack() -> None:
    class _Repo:
        def search_paths(self, project_id, *, query, path_hints=None, limit=20):
            assert path_hints
            assert any("services/checkout" in p for p in path_hints)
            return [
                {
                    "symbol_id": "sym:checkout",
                    "name": "charge",
                    "kind": "function",
                    "file_path": "services/checkout/pay.py",
                    "start_line": 1,
                    "end_line": 20,
                    "body_snippet": "def charge():\n    pass\n",
                    "score": 0.95,
                }
            ]

    paths = extract_paths_from_log_hits(
        [
            {
                "kind": "log",
                "metadata": {"service": "checkout", "message": "failed for user 1"},
                "chunk_text": "Message: failed for user 1",
            }
        ],
        service_map={"checkout": {"default_paths": ["services/checkout"]}},
    )
    assert "services/checkout" in paths

    hits, trace = seed_code_hits_from_logs(
        uuid4(),
        [
            {
                "kind": "log",
                "metadata": {"service": "checkout"},
                "chunk_text": "Message: plain fail",
            }
        ],
        intelligence_repo=_Repo(),
        service_map={"checkout": {"default_paths": ["services/checkout"]}},
    )
    assert len(hits) == 1
    assert hits[0]["file_path"] == "services/checkout/pay.py"
    assert trace["hits_added"] == 1
