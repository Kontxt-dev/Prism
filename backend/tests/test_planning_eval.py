"""Score actual expand ledgers, not gold-vs-gold."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from uuid import uuid4

from app.planning.blast_radius import expand_until_fixed_point
from app.planning.ledger import new_ledger
from tests.test_blast_radius import FakeRepo

_EVAL = Path(__file__).resolve().parents[1] / "scripts" / "planning_eval.py"


def _planning_eval():
    spec = importlib.util.spec_from_file_location("planning_eval", _EVAL)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_score_case_on_actual_go_expand():
    pe = _planning_eval()
    files = [
        "cmd/server/main.go",
        "internal/billing/worker.go",
        "internal/billing/service.go",
        "pkg/http/router.go",
        "internal/billing/handler.go",
        "internal/billing/handler_invoice.go",
        "internal/billing/handler_refund.go",
    ]
    symbols = [
        {"symbol_id": "main", "file_path": "cmd/server/main.go", "name": "main"},
        {"symbol_id": "worker", "file_path": "internal/billing/worker.go", "name": "Worker"},
        {"symbol_id": "svc", "file_path": "internal/billing/service.go", "name": "Service"},
    ]
    repo = FakeRepo(
        files=files,
        symbols=symbols,
        edges=[],
    )
    ledger = new_ledger("Extend Worker and Service in billing. Do not edit every handler.")
    ledger.progress["semantic_parse"] = {
        "grounding": {
            "impl_seeds": [
                "internal/billing/worker.go",
                "internal/billing/service.go",
            ]
        },
    }
    expand_until_fixed_point(
        ledger,
        project_id=str(uuid4()),
        repo=repo,
        seed_hits=[
            {"symbol_id": "main", "file_path": "cmd/server/main.go"},
            {"symbol_id": "worker", "file_path": "internal/billing/worker.go"},
            {"symbol_id": "svc", "file_path": "internal/billing/service.go"},
        ],
        indexed_files=set(files),
    )
    gold = {
        "id": "go_billing_extend",
        "indexed_files": files,
        "gold_change_set": {
            "modify": ["internal/billing/worker.go", "internal/billing/service.go"],
            "create": [],
            "wire": [],
            "read": [],
        },
        "gold_question_concerns": [],
        "repo_decided_concerns": ["place_model"],
    }
    actual = {
        "task_ledger": ledger.task_ledger,
        "round": ledger.round,
    }
    row = pe.score_case(gold, actual)
    assert row["modify_path_validity"] == 1.0
    assert row["create_analog_or_no_analog"] == 1.0
    assert row["file_recall"] >= 1.0
