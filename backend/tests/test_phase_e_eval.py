"""Phase E: continuous quality eval, baseline regression, scanner parity."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.intelligence.eval.compare import compare_reports, load_baseline, save_baseline
from app.intelligence.eval.dataset import load_eval_suite
from app.intelligence.eval.parity import ignore_dirs_parity, language_map_parity
from app.intelligence.eval.runner import EvalRunner
from app.intelligence.scanner import scan_directory

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "eval_suite"
BASELINE_PATH = FIXTURES / "baseline.json"

# Absolute floors — must hold even if baseline is refreshed upward
FLOORS = {
    "avg_symbol_recall": 0.55,
    "avg_file_recall": 0.70,
    "avg_symbol_mrr": 0.50,
    "class_accuracy": 0.70,
}


@pytest.mark.asyncio
async def test_phase_e_eval_suite_meets_floors(tmp_path: Path):
    suite = load_eval_suite(FIXTURES)
    assert suite.cases
    assert suite.root_src is not None

    project_id, repo = await EvalRunner.index_suite_src(suite=suite, db_path=tmp_path / "e.db")
    report = await EvalRunner(repo, project_id).evaluate_suite(suite, mode="lexical")

    assert report.case_count == len(suite.cases)
    assert report.avg_symbol_recall >= FLOORS["avg_symbol_recall"], report.to_dict()
    assert report.avg_file_recall >= FLOORS["avg_file_recall"], report.to_dict()
    assert report.avg_symbol_mrr >= FLOORS["avg_symbol_mrr"], report.to_dict()
    assert report.class_accuracy >= FLOORS["class_accuracy"], report.to_dict()

    # Stack-trace class must localize files near-perfectly
    stack = report.by_class.get("stack_trace") or {}
    if stack:
        assert stack["file_recall"] >= 0.85, stack


@pytest.mark.asyncio
async def test_phase_e_baseline_non_regression(tmp_path: Path):
    suite = load_eval_suite(FIXTURES)
    project_id, repo = await EvalRunner.index_suite_src(suite=suite, db_path=tmp_path / "e.db")
    report = await EvalRunner(repo, project_id).evaluate_suite(suite, mode="lexical")

    if not BASELINE_PATH.is_file():
        save_baseline(BASELINE_PATH, report)
        pytest.skip("baseline.json created — re-run to enforce non-regression")

    baseline = load_baseline(BASELINE_PATH)
    cmp = compare_reports(
        baseline,
        report,
        abs_tolerance=0.03,
        relative_floor=FLOORS,
    )
    assert cmp.ok, cmp.summary()


def test_agent_python_language_map_parity():
    result = language_map_parity()
    assert result["ok"], result


def test_agent_python_ignore_dirs_parity():
    result = ignore_dirs_parity()
    assert result["ok"], result


def test_scanner_inventory_deterministic(tmp_path: Path):
    from app.intelligence.hashing import sha256_hex

    root = FIXTURES / "parity_tree"

    def hasher(path: Path) -> str:
        return sha256_hex(path.read_bytes())

    a = scan_directory(str(root), content_hasher=hasher)
    b = scan_directory(str(root), content_hasher=hasher)
    paths_a = sorted(f.path for f in a.files)
    paths_b = sorted(f.path for f in b.files)
    assert paths_a == paths_b
    assert all("node_modules" not in p.replace("\\", "/") for p in paths_a)
    assert any(p.replace("\\", "/").endswith("src/main.py") for p in paths_a)


def test_compare_detects_regression():
    baseline = {
        "avg_symbol_precision": 0.8,
        "avg_symbol_recall": 0.8,
        "avg_symbol_mrr": 0.8,
        "avg_file_recall": 0.9,
        "class_accuracy": 0.9,
        "by_class": {"feature": {"file_recall": 0.9}},
    }
    current = {
        **baseline,
        "avg_symbol_recall": 0.5,
        "by_class": {"feature": {"file_recall": 0.5}},
    }
    cmp = compare_reports(baseline, current, abs_tolerance=0.02)
    assert not cmp.ok
    assert any(r.name == "avg_symbol_recall" for r in cmp.regressions)
