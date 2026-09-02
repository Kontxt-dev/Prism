"""Select-only question compiler rules."""

from __future__ import annotations

from app.planning.ledger import new_ledger
from app.planning.question_compiler import (
    REGENERATE_ID,
    drop_rejected_labels,
    ensure_regenerate,
    heuristic_questions,
    merge_duplicate_implies,
    recommended_first,
    validate_questions,
)


def test_merge_duplicate_implies():
    merged = merge_duplicate_implies(
        [
            {"id": "queue", "label": "Queue", "implies": "MODIFY enrichment_queue.py worker.py"},
            {"id": "also_queue", "label": "Same files", "implies": "MODIFY worker.py, enrichment_queue.py"},
            {"id": "gateway", "label": "Gateway", "implies": "MODIFY llm_gateway.py"},
        ]
    )
    product = [o for o in merged if o["id"] != REGENERATE_ID]
    assert {o["id"] for o in product} == {"queue", "gateway"}


def test_batch_caps_at_three():
    ledger = new_ledger("x")
    ledger.task_ledger["open_decisions"] = [
        {"id": f"D{i}", "concern": f"c{i}", "why_blocking": f"why {i}", "splits_designs": True}
        for i in range(8)
    ]
    qs = heuristic_questions(ledger, batch=3)
    assert len(qs) <= 3
    validated = validate_questions(qs + qs, batch=3)
    assert len(validated) <= 3


def test_two_to_four_product_options_plus_regenerate_recommended_first():
    ledger = new_ledger("add retry")
    ledger.task_ledger["open_decisions"] = [
        {"id": "D1", "concern": "retry layer", "why_blocking": "Where retries live", "splits_designs": True}
    ]
    ledger.task_ledger["competing_designs"] = {
        "A": {"name": "queue-level retry", "summary": "Match worker/queue.", "files": ["backend/app/index/enrichment_queue.py"]},
        "B": {"name": "gateway-level retry", "summary": "Extend llm_gateway timeout retry.", "files": ["backend/app/infrastructure/llm_gateway.py"]},
    }
    qs = heuristic_questions(ledger, batch=3)
    assert qs
    q = qs[0]
    product = [o for o in q["options"] if o["id"] != REGENERATE_ID]
    assert 2 <= len(product) <= 4
    assert q["options"][-1]["id"] == REGENERATE_ID
    assert q["options"][0]["id"] == q["recommended"]
    assert len(q["header"]) <= 12


def test_validate_drops_questions_with_fewer_than_two_product_options():
    raw = [
        {
            "id": "bad",
            "header": "OnlyOne",
            "question": "Pick?",
            "recommended": "a",
            "options": [{"id": "a", "label": "A", "implies": "MODIFY a.py"}],
        }
    ]
    assert validate_questions(raw, batch=3) == []


def test_ensure_regenerate_and_recommended_first_helpers():
    opts = ensure_regenerate(
        [{"id": "b", "label": "B"}, {"id": "a", "label": "A"}]
    )
    ordered = recommended_first(opts, "a")
    assert ordered[0]["id"] == "a"
    assert ordered[-1]["id"] == REGENERATE_ID


def test_regenerate_labels_dropped_and_alt_options_used():
    ledger = new_ledger("add retry")
    ledger.task_ledger["open_decisions"] = [
        {"id": "D1", "concern": "retry layer", "why_blocking": "Where retries live", "splits_designs": True}
    ]
    ledger.task_ledger["competing_designs"] = {
        "A": {"name": "queue-level retry", "summary": "q", "files": ["q.py"]},
        "B": {"name": "gateway-level retry", "summary": "g", "files": ["g.py"]},
    }
    first = heuristic_questions(ledger, batch=1)[0]
    product_labels = [o["label"] for o in first["options"] if o["id"] != REGENERATE_ID]
    dropped = drop_rejected_labels(first["options"], ledger)
    assert len([o for o in dropped if o["id"] != REGENERATE_ID]) >= 2
    ledger.task_ledger["rejected_option_labels"] = product_labels
    second = heuristic_questions(ledger, batch=1)[0]
    labels = {o["label"] for o in second["options"] if o["id"] != REGENERATE_ID}
    for lab in product_labels:
        assert lab not in labels
    product = [o for o in second["options"] if o["id"] != REGENERATE_ID]
    assert 2 <= len(product) <= 4
    assert second["options"][-1]["id"] == REGENERATE_ID
