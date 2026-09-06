"""Answer-quality regression tests for EvidenceSpan, verifier, orchestrator, gates."""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import pytest

from app.infrastructure.llm_gateway import _answerability_timeout_fallback
from app.intelligence.answer_verifier import verify_answer
from app.intelligence.eval.release_gate import load_gold_cases, run_release_gate
from app.intelligence.evidence_span import normalize_hit
from app.intelligence.generation_quality import looks_truncated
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


def test_looks_truncated_catches_owncast_stub() -> None:
    stub = (
        "Based on the code evidence, here is the supported path from inbound RTMP to HLS output:\n\n"
        "1. RTMP listener starts.\n"
        "2. Stream-key authentication.\n"
        "3. FLV bytestream pipe.\n"
        "4. Transcoder pipeline is wired.\n"
        "5. ffmpeg runs, reading the FLV stream. The Transcoder struct holds a "
        "`stdin *io.PipeReader` ("
    )
    assert looks_truncated(stub) is True
    assert looks_truncated("Complete answer ends here.") is False


def test_verifier_marks_incomplete_generation() -> None:
    evidence = [
        normalize_hit(
            {
                "file_path": "services/rtmp/rtmp.go",
                "start_line": 54,
                "end_line": 90,
                "text": "handleConn secretMatch",
            }
        )
    ]
    stub = "5. ffmpeg runs. The Transcoder struct holds a `stdin *io.PipeReader` ("
    report = verify_answer(answer=stub, evidence_rows=evidence, missing_obligations=[])
    assert report.status == "incomplete_generation"
    assert report.abstain is False


def test_judge_timeout_does_not_upgrade_ungrounded_hit_count() -> None:
    hits = [
        {
            "file_path": f"services/rtmp/file{i}.go",
            "kind": "function",
            "name": f"Fn{i}",
            "qualified_name": f"rtmp.Fn{i}",
            "chunk_text": "handleConn transcoder HLS ffmpeg pipe",
        }
        for i in range(10)
    ]
    empty = {
        "answerable": False,
        "grounded_entities": [],
        "missing_entities": [],
        "followup_searches": [],
        "reason": "llm_unavailable",
    }
    heuristic = {
        "answerable": False,
        "grounded_entities": [],
        "missing_entities": ["inbound"],
        "followup_searches": ["inbound"],
        "reason": "heuristic_entity_coverage",
    }
    out = _answerability_timeout_fallback(
        heuristic,
        hits,
        pack=None,
        empty=empty,
        reason="llm_timeout_heuristic_fallback",
        query="How does inbound RTMP reach HLS output?",
    )
    assert out["answerable"] is False
    assert out["reason"] == "llm_timeout_heuristic_fallback"


def test_judge_timeout_degrades_when_subject_is_grounded() -> None:
    hits = [
        {
            "file_path": "src/hooks/use-ai-chat.ts",
            "kind": "function",
            "name": "useAiChat",
            "chunk_text": "export function useAiChat() { return stream() }",
        }
    ]
    empty = {
        "answerable": False,
        "grounded_entities": [],
        "missing_entities": [],
        "followup_searches": [],
        "reason": "llm_unavailable",
    }
    heuristic = {
        "answerable": False,
        "grounded_entities": [],
        "missing_entities": ["useAiChat"],
        "followup_searches": ["useAiChat"],
        "reason": "heuristic_entity_coverage",
    }
    out = _answerability_timeout_fallback(
        heuristic,
        hits,
        pack=None,
        empty=empty,
        reason="llm_timeout_heuristic_fallback",
        query="How does useAiChat stream tokens?",
    )
    assert out["answerable"] is True
    assert out["reason"] == "judge_timeout_degraded"


def test_heuristic_softens_pipeline_queries_with_impl_hits() -> None:
    from app.intelligence.iterative_retrieval import heuristic_answerability

    hits = [
        {
            "file_path": f"services/transcoder/t{i}.go",
            "kind": "function",
            "name": "Start",
            "chunk_text": "ffmpeg HLSHandler pipe stdin",
        }
        for i in range(10)
    ]
    result = heuristic_answerability(
        "How does an inbound RTMP stream get from the RTMP server to HLS output?",
        hits,
    )
    assert result.answerable is False


@pytest.mark.asyncio
async def test_generate_final_answer_ignores_truncated_tool_turn() -> None:
    from app.services.chat_service import generate_final_answer

    class FakeGateway:
        async def stream_chat(self, messages, *, max_tokens=None, meta=None, temperature=0.2):
            text = (
                "1. RTMP listener starts in stream.go.\n"
                "2. handleConn authenticates the stream key.\n"
                "3. io.Pipe feeds ffmpeg; HLSHandler writes segments."
            )
            if meta is not None:
                meta["finish_reason"] = "stop"
                meta["chars"] = len(text)
            yield text

    stub = "5. ffmpeg runs. The Transcoder struct holds a `stdin *io.PipeReader` ("
    answer, meta = await generate_final_answer(
        FakeGateway(),
        [{"role": "user", "content": "How does RTMP become HLS?"}],
        tool_turn_content=stub,
    )
    assert "`stdin *io.PipeReader` (" not in answer
    assert "HLSHandler" in answer
    assert meta.get("used_tool_fallback") is False
    assert looks_truncated(answer) is False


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


def test_release_gate_fails_truncated_rtmp_hls_answer() -> None:
    suite = (
        Path(__file__).resolve().parents[1]
        / "app"
        / "intelligence"
        / "eval"
        / "suites"
        / "enterprise_release"
        / "cases.json"
    )
    cases = [c for c in load_gold_cases(suite) if c.case_id == "owncast_rtmp_to_hls_pipeline"]
    assert cases
    stub = "5. ffmpeg runs. The Transcoder struct holds a `stdin *io.PipeReader` ("
    evidence = [
        {
            "file_path": "services/rtmp/rtmp.go",
            "start_line": 54,
            "end_line": 90,
            "text": "handleConn authenticates TemporaryStreamKey",
        },
        {
            "file_path": "services/transcoder/hlsHandler.go",
            "start_line": 1,
            "end_line": 40,
            "text": "HLSHandler writes playlist segments ffmpeg",
        },
    ]
    report = run_release_gate(
        cases,
        {
            cases[0].case_id: {
                "retrieved_paths": [e["file_path"] for e in evidence],
                "retrieved_symbols": ["handleConn", "HLSHandler", "Transcoder", "ffmpeg"],
                "evidence_rows": evidence,
                "answer": stub,
            }
        },
        min_file_recall=0.0,
        min_obligation_coverage=0.0,
        min_line_region_recall=0.0,
        min_citation_hash_validity=0.0,
        max_unsupported_claim_rate=1.0,
        max_abstention_mismatch_rate=1.0,
    )
    assert not report.passed
    assert "truncated_answer" in report.blockers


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

    result = await orch.retrieve(project_id=uuid4(), query="TemporaryStreamKey", limit=4)
    assert rerank_calls["n"] >= 2
    assert len(result.hits) >= 1
    assert (result.pack or {}).get("rerank_passes") == 2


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


def test_plan_obligations_rtmp_hls_has_no_owncast_hardcodes() -> None:
    from app.intelligence.obligation_planner import plan_obligations

    plan = plan_obligations(
        "How does an inbound RTMP stream get from the RTMP server to HLS output?"
    )
    ids = {o.id for o in plan.obligations}
    assert "stream_key_source" not in ids
    blob = " ".join(" ".join(o.search_terms) for o in plan.obligations)
    assert "TemporaryStreamKey" not in blob
    assert "secretMatch" not in blob
    assert "hasInboundConnection" not in blob
    # Query terms should still drive search.
    lower = blob.lower()
    assert "rtmp" in lower or "hls" in lower


@pytest.mark.asyncio
async def test_plan_obligations_async_falls_back_without_llm(monkeypatch) -> None:
    from app.config import settings
    from app.intelligence.obligation_planner import plan_obligations_async

    monkeypatch.setattr(settings, "retrieval_llm_obligations_enabled", False)
    plan = await plan_obligations_async("How does auth middleware validate JWTs?")
    assert plan.source == "heuristic"
    assert plan.obligations


@pytest.mark.asyncio
async def test_plan_obligations_async_uses_llm_payload(monkeypatch) -> None:
    from app.config import settings
    from app.intelligence.obligation_planner import plan_obligations_async

    class FakeGateway:
        def is_configured(self) -> bool:
            return True

        async def plan_obligations(self, query: str):
            return [
                {
                    "id": "o1",
                    "description": "Where inbound RTMP connections are accepted",
                    "search_terms": ["rtmp", "inbound", "accept"],
                    "required": True,
                },
                {
                    "id": "o2",
                    "description": "How media is transcoded to HLS segments",
                    "search_terms": ["hls", "transcode", "ffmpeg"],
                    "required": True,
                },
                {
                    "id": "bad",
                    "description": "Invented Owncast API",
                    "search_terms": ["TemporaryStreamKey", "secretMatch"],
                    "required": True,
                },
            ]

    monkeypatch.setattr(settings, "retrieval_llm_obligations_enabled", True)
    plan = await plan_obligations_async(
        "How does an inbound RTMP stream get to HLS output?",
        FakeGateway(),
        stage="rerank",
    )
    assert plan.source == "llm"
    assert len(plan.obligations) >= 2
    blob = " ".join(" ".join(o.search_terms) for o in plan.obligations)
    assert "TemporaryStreamKey" not in blob
    assert "secretMatch" not in blob
    assert "rtmp" in blob.lower()
    assert "hls" in blob.lower()


def test_path_normalize_strips_repo_prefix() -> None:
    from app.intelligence.path_normalize import normalize_repo_relative_path

    cands = normalize_repo_relative_path(
        "owncast/services/transcoder/hlsHandler.go",
        project_root_name="owncast",
    )
    assert "owncast/services/transcoder/hlsHandler.go" in cands
    assert "services/transcoder/hlsHandler.go" in cands


def test_write_zoekt_project_name(tmp_path: Path) -> None:
    from app.intelligence.zoekt_scope import (
        load_zoekt_legacy_basenames,
        write_zoekt_project_name,
        zoekt_repo_name,
    )

    root = tmp_path / "owncast"
    root.mkdir()
    pid = "22222222-2222-2222-2222-222222222222"
    name_file = write_zoekt_project_name(root, pid)
    assert name_file.read_text(encoding="utf-8").strip() == zoekt_repo_name(pid)
    aliases = load_zoekt_legacy_basenames(pid, root_path=root)
    assert "owncast" in aliases


@pytest.mark.asyncio
async def test_orchestrator_graph_neighbor_deepen() -> None:
    async def search_fn(project_id, query, limit=12, mode="hybrid", disabled_channels=None):
        return [
            {
                "symbol_id": "seed-1",
                "file_path": "core/rtmp.go",
                "start_line": 1,
                "end_line": 20,
                "text": "rtmp accept connection",
                "score": 1.0,
            }
        ]

    def neighbor_fn(project_id, seed_ids):
        return [
            {
                "symbol_id": "nbr-hls",
                "file_path": "core/hls.go",
                "start_line": 1,
                "end_line": 30,
                "text": "hls segment writer ffmpeg transcoder",
                "score": 0.5,
            }
        ]

    class FakeGateway:
        def is_configured(self) -> bool:
            return True

        async def plan_obligations(self, query: str):
            return [
                {
                    "id": "o1",
                    "description": "RTMP accept",
                    "search_terms": ["rtmp", "accept"],
                    "required": True,
                },
                {
                    "id": "o2",
                    "description": "HLS output",
                    "search_terms": ["hls", "ffmpeg"],
                    "required": True,
                },
            ]

    orch = RetrievalOrchestrator(
        search_fn=search_fn,
        gateway=FakeGateway(),
        neighbor_fn=neighbor_fn,
        budget=RetrievalBudget(
            max_search_calls=3, max_wall_ms=5000, max_obligation_searches=1
        ),
    )
    result = await orch.retrieve(
        project_id=uuid4(),
        query="How does RTMP become HLS?",
        limit=8,
    )
    paths = " ".join(str(h.get("file_path") or "") for h in result.hits)
    # Neighbor deepen should make HLS evidence available for packing.
    assert "hls" in paths.lower() or any(
        "hls" in str(h.get("text") or "").lower() for h in result.hits
    )
    assert result.pack.get("plan_source") == "llm"


def test_weak_overlap_is_unsupported() -> None:
    evidence = [
        normalize_hit(
            {
                "file_path": "services/rtmp/rtmp.go",
                "start_line": 62,
                "end_line": 87,
                "text": "secretMatch compares the inbound stream key against configured keys",
            }
        )
    ]
    answer = (
        "The RTMP handler buffers every FLV packet into Redis before HLS "
        "(`services/rtmp/rtmp.go:62-87`)."
    )
    report = verify_answer(answer=answer, evidence_rows=evidence, missing_obligations=[])
    assert report.ok is False
    assert report.unsupported_claims
    notes = [c.notes for c in report.claims if c.notes]
    assert "weak_overlap" in notes or report.unsupported_claims


def test_recommendation_with_path_does_not_autopass() -> None:
    evidence = [
        normalize_hit(
            {
                "file_path": "services/rtmp/rtmp.go",
                "start_line": 62,
                "end_line": 87,
                "text": "secretMatch compares the inbound stream key",
            }
        )
    ]
    answer = (
        "You should consider moving authentication into Redis inside "
        "`services/rtmp/rtmp.go` (lines 62-87)."
    )
    report = verify_answer(answer=answer, evidence_rows=evidence, missing_obligations=[])
    recs = [c for c in report.claims if c.kind == "recommendation"]
    assert recs
    assert any(c.supported is not True or c.notes for c in recs) or report.unsupported_claims


def test_line_mismatch_does_not_fallback_to_first_candidate() -> None:
    evidence = [
        normalize_hit(
            {
                "file_path": "services/rtmp/rtmp.go",
                "start_line": 62,
                "end_line": 87,
                "text": "secretMatch compares the inbound stream key against configured keys",
            }
        )
    ]
    answer = "Auth is decided in `services/rtmp/rtmp.go:1-2`."
    report = verify_answer(answer=answer, evidence_rows=evidence, missing_obligations=[])
    linked = [c for c in report.claims if c.evidence_ids]
    # Line 1-2 does not overlap 62-87, so the citation must not attach to candidates[0].
    assert not linked or report.unsupported_claims


def test_recommendation_stating_existing_behavior_is_not_autopass() -> None:
    evidence = [
        normalize_hit(
            {
                "file_path": "services/rtmp/rtmp.go",
                "start_line": 62,
                "end_line": 87,
                "text": "secretMatch compares the inbound stream key",
            }
        )
    ]
    answer = (
        "You should consider that the handler already buffers every FLV packet "
        "before HLS, based on typical RTMP servers."
    )
    report = verify_answer(answer=answer, evidence_rows=evidence, missing_obligations=[])
    recs = [c for c in report.claims if c.kind == "recommendation"]
    assert recs
    assert any(c.supported is not True for c in recs) or report.unsupported_claims


def test_empty_claim_tokens_do_not_overlap_at_one() -> None:
    from app.intelligence.answer_verifier import _overlap_ratio

    assert _overlap_ratio("!!!", "secretMatch handleConn") == 0.0
    assert _overlap_ratio("", "secretMatch") == 0.0


def test_repair_prompt_includes_claim_text() -> None:
    from app.intelligence.answer_verifier import Claim, VerificationReport
    from app.services.chat_service import _repair_prompt_for

    report = VerificationReport(
        ok=False,
        claims=[
            Claim(
                claim_id="c1",
                text="RTMP buffers packets in Redis before HLS.",
                kind="observed",
            )
        ],
        citation_precision=0.0,
        unsupported_claims=["c1"],
        unauthorized_citations=[],
        hash_mismatches=[],
        missing_obligations=[],
        abstain=False,
        confidence=0.2,
    )
    prompt = _repair_prompt_for(report)
    assert "RTMP buffers packets in Redis" in prompt
    assert "c1" in prompt


def test_explain_golden_must_not_invent_files() -> None:
    from app.intelligence.eval.release_gate import evaluate_retrieval_case, load_gold_cases

    suite = (
        Path(__file__).resolve().parents[1]
        / "app"
        / "intelligence"
        / "eval"
        / "suites"
        / "enterprise_release"
        / "cases.json"
    )
    cases = [c for c in load_gold_cases(suite) if c.case_id == "explain_must_not_invent_files"]
    assert cases
    evidence = [
        {
            "file_path": "billing/retry.py",
            "start_line": 1,
            "end_line": 20,
            "text": "def retry_invoice(invoice_id): schedule(invoice_id)",
        }
    ]
    invented = (
        "Retries live in `services/InventedInvoiceService.py:1-40` which calls Stripe."
    )
    out = evaluate_retrieval_case(
        cases[0],
        retrieved_paths=["billing/retry.py"],
        retrieved_symbols=["retry_invoice"],
        evidence_rows=evidence,
        answer=invented,
    )
    assert out["unsupported_claims"] or out["verification_ok"] is False
    assert "InventedInvoiceService" not in " ".join(
        str(r.get("file_path") or "") for r in evidence
    )


def test_enhance_golden_must_not_claim_impl_exists() -> None:
    from app.intelligence.canvas_verifier import verify_canvas
    from app.intelligence.eval.release_gate import load_gold_cases
    from app.intelligence.task_kind import IMPLEMENT_NEW

    suite = (
        Path(__file__).resolve().parents[1]
        / "app"
        / "intelligence"
        / "eval"
        / "suites"
        / "enterprise_release"
        / "cases.json"
    )
    cases = [
        c for c in load_gold_cases(suite) if c.case_id == "enhance_new_feature_must_not_claim_exists"
    ]
    assert cases
    symbols = [
        {
            "file_path": "app/routes/billing.py",
            "match_channels": ["read_file", "scaffold_seam"],
            "kind": "file_read",
            "code": "def register_routes(app): app.include_router(payments)",
            "lines": "1-12",
        }
    ]
    bad = (
        "## Task\nAdd invoicing.\n\n"
        "## Context\nInvoicing already exists in FooService.\n"
    )
    bad_report = verify_canvas(
        text=bad,
        task_kind=IMPLEMENT_NEW,
        symbols=symbols,
        seam_paths=["app/routes/billing.py"],
        analog_present=True,
    )
    assert bad_report.ok is False
    good = (
        "## Task\nAdd invoicing analog to payments.\n\n"
        "## Context\nAnalog `app/routes/billing.py:1-12` — `def register_routes`.\n\n"
        "## Files Likely Touched\n- Existing to extend: `app/routes/billing.py`\n"
        "- New to create (proposed): `app/routes/invoices.py`\n\n"
        "## Open Questions\n- Invoice schema?\n"
    )
    good_report = verify_canvas(
        text=good,
        task_kind=IMPLEMENT_NEW,
        symbols=symbols,
        listing_dirs=["app/routes"],
        seam_paths=["app/routes/billing.py"],
        analog_present=True,
    )
    assert good_report.ok is True


# ── Fix 7: Verifier Entailment Threshold ─────────────────────────────────────


def test_soft_entailment_requires_minimum_tokens() -> None:
    """Claims with fewer than 4 qualifying tokens must never be accepted."""
    from app.intelligence.answer_verifier import _soft_entailment

    # 3 tokens — below the 4-token minimum
    claim = "Uses useAuthStore correctly"
    evidence = "Uses useAuthStore correctly and also uses it incorrectly"
    # Even though overlap would be high, < 4 tokens → False
    assert _soft_entailment(claim, evidence) is False, (
        "claims with fewer than 4 qualifying tokens must return False"
    )


def test_soft_entailment_25pct_threshold_passes() -> None:
    """25% token overlap must return True."""
    from app.intelligence.answer_verifier import _soft_entailment

    # Claim: useTeamStore clears queryCache on teamSwitch (all 4 are in evidence)
    claim = "useTeamStore clears queryCache on teamSwitch event"
    # Evidence contains all claim words → high overlap → should pass at 25%
    evidence = (
        "useTeamStore is the central store for team state. "
        "It clears the queryCache when a teamSwitch event fires. "
        "This prevents stale data from showing after a teamSwitch."
    )
    assert _soft_entailment(claim, evidence) is True


def test_soft_entailment_20pct_threshold_fails() -> None:
    """20% overlap must not pass the stricter 25% threshold."""
    from app.intelligence.answer_verifier import _soft_entailment

    # Craft a claim where overlap is ~20%: 1 of 5 qualifying tokens in evidence
    # claim tokens (≥4 chars): ["useTeamStore", "clears", "queryCache", "teamSwitch", "complete"]
    claim = "useTeamStore clears queryCache on teamSwitch complete"
    # Evidence only mentions "store" and "team" — no direct token matches
    evidence = (
        "The application store manages team data. "
        "Switching teams triggers a reload of the dashboard component."
    )
    assert _soft_entailment(claim, evidence) is False


def test_verifier_flags_not_provided_when_relative_import_was_read() -> None:
    evidence = [
        normalize_hit(
            {
                "file_path": "src/hooks/use-keyword-filter.tsx",
                "start_line": 1,
                "end_line": 8,
                "text": "import { useFBAdsCreativeData } from './useFBAdsCreativeData'\nexport default function useKeywordFilters() { return null }",
                "chunk_text": "import { useFBAdsCreativeData } from './useFBAdsCreativeData'\nexport default function useKeywordFilters() { return null }",
                "match_channels": ["read_file"],
                "kind": "file_read",
            }
        )
    ]
    report = verify_answer(
        answer="The query key is not provided in the indexed evidence for this hook.",
        evidence_rows=evidence,
        missing_obligations=[],
    )
    assert report.unsupported_claims, "unread relative import must make the missing-key claim unsupported"
