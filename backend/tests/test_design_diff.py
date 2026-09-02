"""ClarifyGPT: agree → facts; only diverge may become questions."""

from __future__ import annotations

from app.planning.design_diff import design_diff
from app.planning.ledger import new_ledger


def test_agree_becomes_facts_diverge_is_the_only_question_surface():
    ledger = new_ledger("add retry for failed enrichments")
    ledger.task_ledger["competing_designs"] = {
        "A": {
            "name": "queue-level retry",
            "summary": "Retry in FastAPI worker after enrichment_queue fails. Tests required.",
            "files": ["backend/app/index/enrichment_queue.py", "backend/app/index/worker.py"],
        },
        "B": {
            "name": "gateway-level retry",
            "summary": "Retry around the LLM call in llm_gateway.py. Tests required.",
            "files": ["backend/app/infrastructure/llm_gateway.py"],
        },
    }
    diff = design_diff(ledger)
    assert "tests required" in diff["agree"]
    assert any("framework" in a.lower() for a in diff["agree"])
    assert any("approach:" in d for d in diff["diverge"])
    assert any("file placement" in d for d in diff["diverge"])

    claims = [f["claim"] for f in ledger.task_ledger["facts"]]
    assert "tests required" in claims
    rejected = {c.lower() for c in ledger.task_ledger["rejected_concerns"]}
    assert "which web framework" in rejected
    assert "do you want tests" in rejected
    # Open decisions are not auto-filled here — critic consumes diverge only.
    assert ledger.task_ledger["open_decisions"] == []
