"""Observability catalog routing, query guardrails, evidence cards, live policy."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.core.exceptions import ValidationError
from app.work.observability.catalog_routing import (
    find_matching_saved_search,
    resolve_index_for_service,
)
from app.work.observability.evidence import (
    build_runtime_evidence_section,
    choose_card_limit,
    freeze_log_event_card,
    redact_text,
    slim_assembler_log_hit,
)
from app.work.observability.live_policy import (
    DIGEST_STORE_CAP,
    prefer_live,
    prefer_memory,
)
from app.work.observability.query_guard import validate_es_dsl, validate_splunk_spl
from app.work.observability.splunk_template import (
    annotate_saved_search,
    term_seed_from_saved_search,
)
from app.work.recall.log_query import LogQueryPlan


def test_resolve_index_for_service() -> None:
    binding = SimpleNamespace(
        external_resource_id="logs-*",
        external_meta_json={
            "service_map": {"checkout": {"index": "logs-checkout-prod", "env": "prod"}}
        },
    )
    idx, entry = resolve_index_for_service(binding, ["checkout"])
    assert idx == "logs-checkout-prod"
    assert entry and entry["env"] == "prod"
    assert resolve_index_for_service(binding, ["unknown"])[0] is None
    # Substring must not match (pay ↛ payment).
    binding_pay = SimpleNamespace(
        external_resource_id="logs-*",
        external_meta_json={
            "service_map": {"payment": {"index": "logs-payment", "env": "prod"}}
        },
    )
    assert resolve_index_for_service(binding_pay, ["pay"])[0] is None
    assert resolve_index_for_service(binding_pay, ["Payment"])[0] == "logs-payment"


def test_find_matching_saved_search() -> None:
    catalog = {
        "saved_searches": [
            {
                "id": "ss1",
                "title": "Checkout timeouts",
                "search": "index=logs-checkout error timeout",
            },
            {"id": "ss2", "title": "Auth failures", "search": "index=logs-auth"},
        ]
    }
    hit = find_matching_saved_search(
        catalog, services=["checkout"], terms=["timeout", "error"]
    )
    assert hit and hit["id"] == "ss1"


def test_validate_splunk_forbids_delete() -> None:
    with pytest.raises(ValidationError):
        validate_splunk_spl("search index=main | delete earliest=-1h")
    ok = validate_splunk_spl(
        "search index=main (error) earliest=-1h latest=now | head 10"
    )
    assert "earliest=" in ok


def test_validate_es_requires_range() -> None:
    with pytest.raises(ValidationError):
        validate_es_dsl({"query": {"match_all": {}}})
    dsl = {
        "size": 8,
        "query": {
            "bool": {
                "filter": [{"range": {"@timestamp": {"gte": "now-1h", "lte": "now"}}}],
                "must": [{"query_string": {"query": "error"}}],
            }
        },
    }
    assert validate_es_dsl(dsl)["size"] == 8


def test_redact_and_evidence_card() -> None:
    text = redact_text("token=supersecrettoken123 user@example.com")
    assert text and "[REDACTED]" in text and "[REDACTED_EMAIL]" in text
    card = freeze_log_event_card(
        {
            "title": "Timeout",
            "message": "api_key=abcd1234efgh password=nope",
            "source": "live",
            "provider": "elasticsearch",
            "extra_fat_field": "should_be_dropped",
        },
        query_plan={"time_gte": "now-1h", "time_lte": "now"},
        query_used="timeout OR error",
        index_pattern="logs-*",
    )
    assert card["provenance"]["index_pattern"] == "logs-*"
    assert "REDACTED" in (card["message"] or "")
    assert "extra_fat_field" not in card
    section = build_runtime_evidence_section([card], token_budget=500)
    assert section["section"] == "runtime_evidence"
    assert choose_card_limit(has_rich_memory=True) == 5
    assert choose_card_limit(has_rich_memory=False) == 5


def test_slim_assembler_log_hit_strips_body() -> None:
    fat = {
        "kind": "log",
        "file_path": "elasticsearch-log/foo",
        "qualified_name": "TimeoutError",
        "chunk_text": "x" * 5000,
        "body_snippet": "y" * 5000,
    }
    slim = slim_assembler_log_hit(fat)
    assert len(slim["chunk_text"] or "") <= 120
    assert len(slim["body_snippet"] or "") <= 120


def test_live_policy_investigate_always_live() -> None:
    plan = LogQueryPlan(mode="investigate")
    assert prefer_live(plan) is True
    assert prefer_memory(plan, conclusions=[{"id": "1"}], digest_hits=[{}] * 5) is False


def test_live_policy_memory_when_rich() -> None:
    from datetime import UTC, datetime

    plan = LogQueryPlan(mode="search", time_gte="now-24h")
    assert prefer_live(plan) is False
    fresh = {
        "metadata": {"count": 3, "last_seen": datetime.now(UTC).isoformat()}
    }
    assert prefer_memory(plan, conclusions=[{"id": "1"}], digest_hits=[fresh]) is True
    assert prefer_memory(plan, conclusions=[], digest_hits=[fresh, fresh, fresh]) is True
    assert prefer_memory(plan, conclusions=[], digest_hits=[fresh]) is False


def test_live_policy_short_window_forces_live() -> None:
    plan = LogQueryPlan(mode="search", time_gte="now-30m")
    assert prefer_live(plan) is True


def test_digest_store_cap() -> None:
    assert DIGEST_STORE_CAP == 40
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / "app" / "work" / "adapters"
    for rel in ("elasticsearch/signatures.py", "splunk/signatures.py"):
        src = (root / rel).read_text()
        assert "DIGEST_CAP = 40" in src, rel


def test_splunk_template_skips_tokens() -> None:
    annotated = annotate_saved_search(
        {"id": "t1", "search": "index=main error status=$status$"}
    )
    assert annotated["has_tokens"] is True
    assert annotated["term_seed_ok"] is False
    seed, reason = term_seed_from_saved_search(annotated)
    assert seed is None
    assert reason == "tokens"


def test_splunk_template_plain_seed() -> None:
    annotated = annotate_saved_search(
        {
            "id": "t2",
            "search": 'search index="logs-checkout" (timeout OR error) earliest=-1h | stats count',
        }
    )
    seed, reason = term_seed_from_saved_search(annotated)
    assert reason is None
    assert seed is not None
    assert "timeout" in seed
    assert "stats" not in seed
    assert "index=" not in seed.lower()
