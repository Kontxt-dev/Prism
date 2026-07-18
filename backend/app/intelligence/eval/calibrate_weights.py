"""Calibrate hybrid channel weights from held-out eval outcomes.

Usage:
  python -m app.intelligence.eval.calibrate_weights --suite tests/fixtures/eval_suite
"""

from __future__ import annotations

import argparse
import asyncio
import json
from copy import deepcopy
from pathlib import Path
from typing import Any

from app.intelligence.eval.runner import EvalReport, run_eval_suite
from app.intelligence.query_classify import QueryClass, _weights_for


def _score_report(report: EvalReport) -> float:
    """Single objective: file recall + symbol MRR with light class accuracy."""
    return (
        0.45 * float(report.avg_file_recall)
        + 0.40 * float(report.avg_symbol_mrr)
        + 0.15 * float(report.class_accuracy)
    )


def _candidate_weight_sets() -> list[dict[str, dict[str, float]]]:
    """Small discrete grid around current defaults (efficient, not exhaustive)."""
    bases = {qc: _weights_for(qc) for qc in QueryClass}
    grids: list[dict[str, dict[str, float]]] = [deepcopy(bases)]

    # Boost exact/path for identifier-heavy accuracy
    ident = deepcopy(bases)
    ident[QueryClass.IDENTIFIER]["exact"] = 2.4
    ident[QueryClass.IDENTIFIER]["exact_code"] = 2.0
    ident[QueryClass.IDENTIFIER]["lexical"] = 1.6
    grids.append(ident)

    # Boost map/graph for architecture
    arch = deepcopy(bases)
    arch[QueryClass.ARCHITECTURE]["map"] = 2.2
    arch[QueryClass.ARCHITECTURE]["graph"] = 1.9
    arch[QueryClass.FEATURE]["map"] = 1.5
    grids.append(arch)

    # Boost sparse/dense for feature/general
    feat = deepcopy(bases)
    feat[QueryClass.FEATURE]["sparse"] = 1.6
    feat[QueryClass.FEATURE]["dense"] = 1.7
    feat[QueryClass.GENERAL]["sparse"] = 1.4
    feat[QueryClass.GENERAL]["dense"] = 1.3
    grids.append(feat)

    return grids


async def calibrate(
    *,
    suite_path: Path,
    mode: str = "hybrid",
) -> dict[str, Any]:
    best: dict[str, Any] | None = None
    trials: list[dict[str, Any]] = []
    for idx, weight_table in enumerate(_candidate_weight_sets()):
        # Flatten to a single override used for all classes by averaging active keys —
        # the runner accepts channel_weights applied globally; we evaluate each class
        # default by running without override for trial 0, and with FEATURE weights
        # as a representative override for later trials.
        channel_weights = None
        if idx > 0:
            channel_weights = weight_table[QueryClass.FEATURE]
        report = await run_eval_suite(
            suite_path,
            mode=mode,
            channel_weights=channel_weights,
        )
        score = _score_report(report)
        trial = {
            "trial": idx,
            "score": score,
            "avg_file_recall": report.avg_file_recall,
            "avg_symbol_mrr": report.avg_symbol_mrr,
            "class_accuracy": report.class_accuracy,
            "channel_weights": channel_weights,
        }
        trials.append(trial)
        if best is None or score > best["score"]:
            best = trial

    return {
        "best": best,
        "trials": trials,
        "recommendation": (
            "Keep defaults"
            if best and best["trial"] == 0
            else "Consider promoting trial channel_weights into query_classify._weights_for"
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Calibrate Prism hybrid retrieval weights")
    parser.add_argument(
        "--suite",
        type=Path,
        default=Path("tests/fixtures/eval_suite"),
        help="Path to eval suite directory or JSON",
    )
    parser.add_argument("--mode", default="hybrid")
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()
    result = asyncio.run(calibrate(suite_path=args.suite, mode=args.mode))
    text = json.dumps(result, indent=2)
    print(text)
    if args.out:
        args.out.write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
