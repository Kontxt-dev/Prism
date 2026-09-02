"""Completeness gates are the stop condition, not turn caps."""

from __future__ import annotations

from app.planning.completeness import (
    can_compose,
    change_set_paths_valid,
    coerce_existing_creates,
    evaluate_pre_compose_gates,
    layer_auditor_complete,
)
from app.planning.ledger import LAYER_KEYS, change_entry, create_entry, new_ledger


def _cover_all(ledger, *, missing: str | None = None) -> None:
    for key in LAYER_KEYS:
        ledger.task_ledger["layer_coverage"][key] = {
            "state": "not_applicable",
            "reason": f"{key} not required for this change",
        }
    if missing:
        ledger.task_ledger["layer_coverage"][missing] = {"state": "missing", "reason": ""}


def test_layer_missing_without_reason_fails():
    ledger = new_ledger("add retry")
    ok, errs = layer_auditor_complete(ledger)
    assert ok is True

    _cover_all(ledger)
    ledger.task_ledger["layer_coverage"]["tests"] = {"state": "covered", "reason": ""}
    ok, errs = layer_auditor_complete(ledger)
    assert ok is False
    assert any("tests" in e and "reason" in e for e in errs)


def test_create_must_have_analog_and_must_not_already_exist():
    ledger = new_ledger("x")
    indexed = {"backend/app/services/chat_service.py"}
    ledger.upsert_change(
        "create",
        create_entry(path="backend/app/services/notification_service.py", purpose="notify"),
    )
    ok, errs = change_set_paths_valid(ledger, indexed)
    assert ok is False
    assert any("pattern_from" in e for e in errs)

    ledger.task_ledger["change_set"]["create"] = []
    ledger.upsert_change(
        "create",
        create_entry(
            path="backend/app/services/chat_service.py",
            purpose="exists",
            pattern_from="backend/app/services/chat_service.py",
        ),
    )
    ok, errs = change_set_paths_valid(ledger, indexed)
    assert ok is False
    assert any("already exists" in e for e in errs)


def test_create_existing_path_coerced_to_modify():
    ledger = new_ledger("x")
    indexed = {"backend/app/services/chat_service.py"}
    ledger.upsert_change(
        "create",
        create_entry(
            path="backend/app/services/chat_service.py",
            purpose="exists",
            pattern_from="backend/app/services/chat_service.py",
        ),
    )
    assert coerce_existing_creates(ledger, indexed) is True
    assert ledger.task_ledger["change_set"]["create"] == []
    assert any(
        e["path"] == "backend/app/services/chat_service.py"
        for e in ledger.task_ledger["change_set"]["modify"]
    )


def test_modify_invented_path_fails():
    ledger = new_ledger("x")
    ledger.upsert_change("modify", change_entry(path="totally/invented.py", why="nope"))
    ok, errs = change_set_paths_valid(ledger, {"backend/app/index/worker.py"})
    assert ok is False
    assert any("invented.py" in e for e in errs)


def test_can_compose_requires_fixed_point_and_empty_open_decisions():
    ledger = new_ledger("x")
    _cover_all(ledger)
    indexed = {"backend/app/index/worker.py"}
    ledger.upsert_change("modify", change_entry(path="backend/app/index/worker.py"))
    ledger.task_ledger["change_set_fixed_point"] = False
    assert can_compose(ledger, indexed) is False

    ledger.task_ledger["change_set_fixed_point"] = True
    ledger.task_ledger["open_decisions"] = [{"id": "D1", "concern": "channel"}]
    ok, failures = evaluate_pre_compose_gates(ledger, indexed_files=indexed)
    assert ok is False
    assert any("open_decisions" in f for f in failures)

    ledger.task_ledger["open_decisions"] = []
    assert can_compose(ledger, indexed) is True


def test_grounding_complete_requires_tier0_in_change_set_or_pending():
    from app.planning.completeness import grounding_complete

    ledger = new_ledger("x")
    indexed = {"src/stores/useTeamStore.ts", "src/components/NavMain.tsx"}
    ledger.progress["grounded_tier0"] = ["src/stores/useTeamStore.ts"]
    ledger.task_ledger["change_set_fixed_point"] = True
    ok, errs = grounding_complete(ledger, indexed)
    assert ok is False
    assert any("useTeamStore" in e for e in errs)
    ledger.upsert_change("modify", change_entry(path="src/stores/useTeamStore.ts"))
    ok, errs = grounding_complete(ledger, indexed)
    assert ok is True, errs


def test_planning_eval_gold_self_check():
    import importlib.util
    from pathlib import Path

    candidates = [
        Path(__file__).resolve().parents[1] / "scripts" / "planning_eval.py",
        Path("/workspace/backend/scripts/planning_eval.py"),
        Path(__file__).resolve().parents[2] / "backend" / "scripts" / "planning_eval.py",
    ]
    script = next((p for p in candidates if p.is_file()), None)
    assert script is not None, f"planning_eval.py not found in {candidates}"
    spec = importlib.util.spec_from_file_location("planning_eval", script)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    suite = mod.load_suite(Path(__file__).resolve().parent / "fixtures" / "planning_suite")
    assert suite
    gold = next(c for c in suite if c["id"] == "notifications_enrichment_fail")
    row = mod.score_case(gold, None)
    assert row["modify_path_validity"] == 1.0
    assert row["create_analog_or_no_analog"] == 1.0
    assert row["file_recall"] == 1.0
    assert row["key_question_coverage"] == 1.0
    spa_case = next(c for c in suite if c["id"] == "spa_extend_nav_store")
    frow = mod.score_case(spa_case, None)
    assert frow["modify_path_validity"] == 1.0
    assert frow["create_analog_or_no_analog"] == 1.0
    assert frow["file_recall"] == 1.0
    for entry in gold["gold_change_set"]["create"]:
        assert entry["pattern_from"] in gold["indexed_files"]
        assert entry["path"] not in gold["indexed_files"]
    invented = {
        "gold_change_set": {
            "modify": ["not/a/real/file.py"],
            "create": gold["gold_change_set"]["create"],
            "wire": [],
            "read": [],
        }
    }
    bad = mod.score_case(gold, invented)
    assert bad["modify_path_validity"] < 1.0
    assert bad["file_recall"] < 1.0
