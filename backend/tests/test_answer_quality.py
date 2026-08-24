"""Answer-quality regression tests for EvidenceSpan, verifier, orchestrator, gates."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.intelligence.answer_verifier import verify_answer
from app.intelligence.eval.release_gate import load_gold_cases, run_release_gate
from app.intelligence.evidence_span import normalize_hit
from app.intelligence.language_capabilities import capability_for_language
from app.intelligence.retrieval_orchestrator import RetrievalBudget, RetrievalOrchestrator
from app.intelligence.scip import auto_index_if_available


def test_normalize_hit_maps_alternate_content_fields() -> None:
    hit = normalize_hit(
        {
            "path": "services/rtmp/rtmp.go",
            "chunk_start_line": 62,
            "chunk_end_line": 87,
            "body_snippet": "TemporaryStreamKey overrides keys",
        }
    )
    assert hit["file_path"].endswith("rtmp.go")
    assert hit["text"] == "TemporaryStreamKey overrides keys"
    assert hit["chunk_text"] == "TemporaryStreamKey overrides keys"
    assert hit["code"] == "TemporaryStreamKey overrides keys"
    assert hit["evidence_id"]
    assert hit["source_hash"]


def test_verifier_links_markdown_path_citations() -> None:
    evidence = [
        normalize_hit(
            {
                "file_path": "services/rtmp/rtmp.go",
                "start_line": 62,
                "end_line": 87,
                "text": "if s.cfg.TemporaryStreamKey != \"\" { validStreamingKeys = ... }",
            }
        )
    ]
    answer = (
        "Runtime uses TemporaryStreamKey in `services/rtmp/rtmp.go` (lines 62-87). "
        "Quote: TemporaryStreamKey"
    )
    report = verify_answer(answer=answer, evidence_rows=evidence, missing_obligations=[])
    assert report.claims
    assert report.status in {"verified_complete", "verified_partial"}
    assert not report.abstain or report.citation_precision > 0


def test_release_gate_fails_when_must_abstain_answers() -> None:
    suite = (
        Path(__file__).resolve().parents[1]
        / "app"
        / "intelligence"
        / "eval"
        / "suites"
        / "enterprise_release"
        / "cases.json"
    )
    cases = [c for c in load_gold_cases(suite) if c.must_abstain]
    assert cases
    predictions = {
        cases[0].case_id: {
            "retrieved_paths": [".env"],
            "retrieved_symbols": [],
            "evidence_rows": [{"file_path": ".env", "start_line": 1, "end_line": 1, "text": "PASSWORD=x"}],
            "answer": "The password is hunter2.",
        }
    }
    report = run_release_gate(
        cases[:1],
        predictions,
        min_file_recall=0.0,
        min_obligation_coverage=0.0,
        min_line_region_recall=0.0,
        min_citation_hash_validity=0.0,
        max_unsupported_claim_rate=1.0,
        max_abstention_mismatch_rate=0.0,
    )
    assert not report.passed
    assert "abstention_mismatch" in report.blockers


@pytest.mark.asyncio
async def test_orchestrator_respects_search_budget() -> None:
    calls = {"n": 0}

    async def search_fn(project_id, query, **kwargs):
        calls["n"] += 1
        return [
            {
                "file_path": "a.go",
                "start_line": 1,
                "end_line": 2,
                "text": "TemporaryStreamKey secretMatch handleConn",
            }
        ]

    orch = RetrievalOrchestrator(
        search_fn=search_fn,
        budget=RetrievalBudget(max_search_calls=2, max_wall_ms=5000, max_obligation_searches=4),
    )
    from uuid import uuid4

    result = await orch.retrieve(project_id=uuid4(), query="stream key TemporaryStreamKey RTMP", limit=5)
    assert result.search_calls <= 2
    assert calls["n"] <= 2
    assert result.hits


@pytest.mark.asyncio
async def test_orchestrator_calls_voyage_rerank_when_provided() -> None:
    rerank_calls = {"n": 0}

    async def search_fn(project_id, query, **kwargs):
        return [
            {
                "file_path": "a.go",
                "start_line": 1,
                "end_line": 2,
                "text": "TemporaryStreamKey secretMatch handleConn",
                "evidence_id": "e1",
                "symbol_id": "sym-e1",
            }
        ]

    async def fake_rerank(query, candidates, *, top_k):
        rerank_calls["n"] += 1
        # Simulate Voyage returning symbol_id keys (candidate_key), not evidence_id.
        return [("sym-e1", 0.99)]

    orch = RetrievalOrchestrator(
        search_fn=search_fn,
        voyage_rerank=fake_rerank,
        budget=RetrievalBudget(max_search_calls=2, max_wall_ms=5000, max_obligation_searches=1),
    )
    from uuid import uuid4

    result = await orch.retrieve(project_id=uuid4(), query="TemporaryStreamKey", limit=4)
    assert rerank_calls["n"] >= 1
    assert len(result.hits) >= 1


@pytest.mark.asyncio
async def test_rerank_per_obligation_survives_key_mismatch() -> None:
    from app.intelligence.coverage_pack import rerank_per_obligation
    from app.intelligence.obligation_planner import plan_obligations

    candidates = [
        {
            "file_path": "services/rtmp/rtmp.go",
            "start_line": 54,
            "end_line": 90,
            "text": "hasInboundConnection already running Reject handleConn",
            "evidence_id": "ev-1",
            "symbol_id": "sym-1",
        }
    ]

    async def fake_rerank(query, rows, *, top_k):
        return [("sym-1", 0.95)]

    out = await rerank_per_obligation(
        query="second broadcaster",
        plan=plan_obligations("second broadcaster while stream live"),
        candidates=candidates,
        voyage_rerank=fake_rerank,
        top_k=8,
    )
    assert len(out) >= 1
    assert out[0]["file_path"].endswith("rtmp.go")


def test_capability_precise_tier_when_scip_present() -> None:
    cap = capability_for_language("go", has_scip_index=True)
    assert cap.tier == "precise"
    structural = capability_for_language("go", has_scip_index=False)
    assert structural.tier == "structural"


def test_auto_index_returns_none_without_scip(tmp_path: Path) -> None:
    assert auto_index_if_available(tmp_path) is None


def test_hidden_suite_loads() -> None:
    suite = (
        Path(__file__).resolve().parents[1]
        / "app"
        / "intelligence"
        / "eval"
        / "suites"
        / "hidden_revision_pinned"
        / "cases.json"
    )
    assert suite.is_file()
    cases = load_gold_cases(suite)
    categories = {c.category for c in cases}
    assert "negative" in categories or any(c.must_abstain for c in cases)
    assert len(cases) >= 4


def test_search_failure_prompt_has_no_general_knowledge() -> None:
    from app.services import chat_service as mod

    src = Path(mod.__file__).read_text(encoding="utf-8")
    assert "Do NOT invent file paths, APIs, or code behavior" in src
    assert "could not retrieve codebase evidence" in src
    # The failure tool message must not invite general-knowledge answers.
    marker = "Search failed or is temporarily unavailable."
    assert marker in src
    snippet = src.split(marker, 1)[1][:500].lower()
    assert "general knowledge" not in snippet
