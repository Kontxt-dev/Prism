"""Ask-or-Assume critic: ScoreOnto → ReRank → GatePrune (six gates)."""

from __future__ import annotations

from app.planning import critic as critic_mod
from app.planning.critic import evaluate, gate_prune, rerank, score_onto
from app.planning.ledger import new_ledger
from app.planning.planning_loop import ingest_answers
from app.planning.question_compiler import REGENERATE_ID


def _ledger_with_diverge() -> "object":
    ledger = new_ledger("add retry")
    ledger.task_ledger["design_diff"] = {
        "agree": ["tests required"],
        "diverge": ["retry layer"],
    }
    ledger.progress["seeds"] = [
        {"path": "backend/app/index/enrichment_queue.py"},
        {"path": "backend/app/index/worker.py"},
    ]
    return ledger


def test_score_rerank_gate_order():
    order: list[str] = []
    orig_score, orig_rank, orig_prune = critic_mod.score_onto, critic_mod.rerank, critic_mod.gate_prune

    def score(ledger):
        order.append("score")
        return orig_score(ledger)

    def rank(cands):
        order.append("rerank")
        return orig_rank(cands)

    def prune(cands, ledger):
        order.append("prune")
        return orig_prune(cands, ledger)

    critic_mod.score_onto = score  # type: ignore[method-assign]
    critic_mod.rerank = rank  # type: ignore[method-assign]
    critic_mod.gate_prune = prune  # type: ignore[method-assign]
    try:
        evaluate(_ledger_with_diverge())
    finally:
        critic_mod.score_onto = orig_score
        critic_mod.rerank = orig_rank
        critic_mod.gate_prune = orig_prune
    assert order == ["score", "rerank", "prune"]


def test_rerank_orders_by_information_gain():
    ranked = rerank(
        [
            {"concern": "low", "gain": 0.1, "splits_designs": True},
            {"concern": "high", "gain": 0.95, "splits_designs": True},
        ]
    )
    assert ranked[0]["concern"] == "high"


def test_gate_already_in_repo_drops_framework_when_fastapi_exists():
    ledger = _ledger_with_diverge()
    ledger.add_fact("web framework already chosen by the repo: FastAPI")
    ledger.task_ledger["design_diff"]["diverge"] = ["which web framework"]
    kept, _ = gate_prune(score_onto(ledger), ledger)
    assert not any("framework" in str(c.get("concern") or "").lower() for c in kept)


def test_gate_already_answered():
    ledger = _ledger_with_diverge()
    ledger.task_ledger["answer_log"] = [
        {"round": 0, "question_id": "retry layer", "option_id": "queue", "implies": "MODIFY queue"}
    ]
    kept, _ = gate_prune(score_onto(ledger), ledger)
    assert not any(c.get("concern") == "retry layer" for c in kept)


def test_gate_not_blocking_inference_dropped():
    ledger = _ledger_with_diverge()
    ledger.task_ledger["design_diff"]["diverge"] = []
    ledger.task_ledger["inferences"] = [
        {"claim": "maybe use redis", "confidence": 0.4, "evidence_paths": []}
    ]
    kept, _ = gate_prune(score_onto(ledger), ledger)
    assert not any("redis" in str(c.get("concern") or "").lower() for c in kept)


def test_gate_unanswerable_sets_thin_evidence():
    ledger = _ledger_with_diverge()
    ledger.task_ledger["open_decisions"] = [
        {
            "id": "sym",
            "concern": "rename internal identifier handle_fail",
            "splits_designs": True,
            "why_blocking": "symbol",
        }
    ]
    kept, thin = gate_prune(score_onto(ledger), ledger)
    assert thin is True
    assert not any("handle_fail" in str(c.get("concern") or "") for c in kept)


def test_gate_low_information_gain():
    ledger = _ledger_with_diverge()
    ledger.task_ledger["design_diff"]["diverge"] = []
    cands = [{"id": "x", "concern": "wording", "splits_designs": False, "gain": 0.05, "source": "x"}]
    kept, _ = gate_prune(cands, ledger)
    assert kept == []


def test_gate_redundant_same_concern():
    ledger = _ledger_with_diverge()
    ledger.task_ledger["design_diff"]["diverge"] = ["retry layer", "retry layer"]
    scored = score_onto(ledger)
    kept, _ = gate_prune(scored, ledger)
    retry = [c for c in kept if c.get("concern") == "retry layer"]
    assert len(retry) <= 1


def test_thin_evidence_means_ask_false():
    ledger = new_ledger("add retry")
    ledger.task_ledger["design_diff"] = {"agree": [], "diverge": ["retry layer"]}
    ledger.progress["seeds"] = []
    verdict = evaluate(ledger, assemble_confidence=0.1)
    assert verdict["thin_evidence"] is True
    assert verdict["ask"] is False


def test_high_confidence_inference_promoted_to_fact():
    ledger = _ledger_with_diverge()
    ledger.task_ledger["inferences"] = [
        {
            "claim": "retries belong in the queue",
            "confidence": 0.91,
            "evidence_paths": ["backend/app/index/enrichment_queue.py"],
        }
    ]
    evaluate(ledger, auto_fact_confidence=0.85)
    claims = [f["claim"] for f in ledger.task_ledger["facts"]]
    assert "retries belong in the queue" in claims
    assert all(f.get("source") == "inference" for f in ledger.task_ledger["facts"] if "retries belong" in f["claim"])


def test_regenerate_is_not_a_product_fact():
    ledger = new_ledger("x")
    ledger.task_ledger["pending_questions"] = [
        {
            "id": "D1",
            "options": [
                {"id": "queue", "label": "Queue", "implies": "MODIFY q.py"},
                {"id": REGENERATE_ID, "label": "None of these", "implies": ""},
            ],
        }
    ]
    ingest_answers(ledger, {"D1": [REGENERATE_ID]})
    claims = [f["claim"] for f in ledger.task_ledger["facts"]]
    assert not any("D1 =" in c for c in claims)
    assert ledger.progress["reflection"]
    assert "regenerate" in ledger.progress["last_deepen_reason"]


def test_designs_citing_ungrown_files_are_thin_not_asked():
    ledger = _ledger_with_diverge()
    ledger.task_ledger["competing_designs"] = {
        "A": {"name": "a", "summary": "", "files": ["backend/app/index/enrichment_queue.py"]},
        "B": {"name": "b", "summary": "", "files": ["not/grown/yet.py"]},
    }
    verdict = evaluate(ledger)
    assert verdict["thin_evidence"] is True
    assert verdict["ask"] is False
