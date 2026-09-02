"""Dual Session Ledger: progress reset vs task_ledger survival."""

from __future__ import annotations

from app.planning.ledger import (
    PlanningLedger,
    change_entry,
    empty_progress,
    new_ledger,
    planning_payload_summary,
)


def test_reset_progress_keeps_facts_and_wipes_inner_state():
    ledger = new_ledger("add retry for failed enrichments")
    ledger.add_fact("Enrichment runs in enrichment_queue.py", evidence_paths=["backend/app/index/enrichment_queue.py"])
    ledger.progress["seeds"] = [{"path": "backend/app/index/enrichment_queue.py"}]
    ledger.progress["locate_step"] = "bodies"
    ledger.progress["inner_round"] = 3
    ledger.progress["reflection"] = "stale"

    ledger.reset_progress()

    assert ledger.progress["seeds"] == []
    assert ledger.progress["locate_step"] == "tree"
    assert ledger.progress["reflection"] == ""
    assert ledger.progress["inner_round"] == 3
    claims = [f["claim"] for f in ledger.task_ledger["facts"]]
    assert "Enrichment runs in enrichment_queue.py" in claims


def test_invalidate_change_set_on_answer_keeps_facts_clears_set_increments_round():
    ledger = new_ledger("add notifications")
    ledger.add_fact("keep me", source="user")
    ledger.upsert_change("modify", change_entry(path="backend/app/index/worker.py", why="hook", change="notify"))
    ledger.task_ledger["pending_questions"] = [{"id": "D1"}]
    ledger.task_ledger["change_set_fixed_point"] = True
    ledger.task_ledger["prompt_critic_passed"] = True
    ledger.progress = empty_progress()
    ledger.progress["seeds"] = [{"path": "x.py"}]
    ledger.round = 0

    ledger.invalidate_change_set_on_answer()

    assert ledger.round == 1
    assert ledger.change_set_paths() == set()
    assert ledger.task_ledger["pending_questions"] == []
    assert ledger.task_ledger["change_set_fixed_point"] is False
    assert ledger.task_ledger["prompt_critic_passed"] is False
    assert ledger.progress["seeds"] == []
    assert any(f["claim"] == "keep me" for f in ledger.task_ledger["facts"])


def test_from_dict_roundtrip_and_payload_omits_full_change_set():
    ledger = new_ledger("x")
    ledger.status = "questioning"
    ledger.task_ledger["pending_questions"] = [{"id": "D1", "question": "Where?"}]
    ledger.upsert_change("modify", change_entry(path="a.py"))
    dumped = ledger.to_dict()
    restored = PlanningLedger.from_dict(dumped)
    assert restored.original_request == "x"
    assert restored.pending_questions()[0]["id"] == "D1"

    summary = planning_payload_summary(restored)
    assert summary["planning_status"] == "questioning"
    assert summary["pending_questions"][0]["id"] == "D1"
    assert "change_set" not in summary
    assert summary["round"] == 0


def test_no_analog_facts_parsed_from_claim():
    ledger = new_ledger("x")
    ledger.add_fact("no_analog:backend/app/services/notification_service.py", source="user")
    assert "backend/app/services/notification_service.py" in ledger.no_analog_facts()


def test_rejected_option_labels_survive_from_dict():
    ledger = new_ledger("x")
    assert ledger.task_ledger["rejected_option_labels"] == []
    restored = PlanningLedger.from_dict({"original_request": "x", "task_ledger": {"facts": []}})
    assert restored.task_ledger["rejected_option_labels"] == []
    ledger.task_ledger["rejected_option_labels"] = ["Queue-level retry (recommended)"]
    again = PlanningLedger.from_dict(ledger.to_dict())
    assert again.task_ledger["rejected_option_labels"] == ["Queue-level retry (recommended)"]
