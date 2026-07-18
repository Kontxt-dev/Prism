"""Phase E: offline evaluation and continuous quality for codebase intelligence."""

from app.intelligence.eval.compare import CompareResult, compare_reports, load_baseline, save_baseline
from app.intelligence.eval.dataset import EvalCase, EvalSuite, load_eval_suite
from app.intelligence.eval.parity import (
    extract_go_language_map,
    extract_go_ignore_dirs,
    language_map_parity,
    ignore_dirs_parity,
)
from app.intelligence.eval.runner import EvalReport, EvalRunner, run_eval_suite

__all__ = [
    "CompareResult",
    "EvalCase",
    "EvalReport",
    "EvalRunner",
    "EvalSuite",
    "compare_reports",
    "extract_go_ignore_dirs",
    "extract_go_language_map",
    "ignore_dirs_parity",
    "language_map_parity",
    "load_baseline",
    "load_eval_suite",
    "run_eval_suite",
    "save_baseline",
]
