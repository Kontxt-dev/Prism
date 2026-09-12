"""CI gate: fail if offline eval regresses more than 3% absolute vs baseline."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

_BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(_BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(_BACKEND_ROOT))


CORE_METRICS = (
    "avg_file_recall",
    "avg_file_precision",
    "avg_file_ndcg",
    "avg_symbol_recall",
    "avg_exclusion_respect",
)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--suite",
        default=str(
            Path(__file__).resolve().parents[1]
            / "tests"
            / "fixtures"
            / "eval_suite"
        ),
    )
    parser.add_argument(
        "--baseline",
        default=None,
        help="Path to baseline JSON (defaults to suite/baseline.json)",
    )
    parser.add_argument("--mode", default="lexical")
    parser.add_argument("--threshold", type=float, default=0.03)
    parser.add_argument(
        "--write-baseline",
        action="store_true",
        help="Overwrite baseline with current metrics and exit 0",
    )
    args = parser.parse_args()

    suite_dir = Path(args.suite)
    baseline_path = Path(args.baseline) if args.baseline else suite_dir / "baseline.json"

    from app.config import settings
    from app.intelligence.eval.runner import run_eval_suite_sync

    # Offline CI must not depend on Zoekt/Qdrant network services.
    settings.zoekt_enabled = False
    settings.qdrant_enabled = False
    settings.neural_reranker_enabled = False
    settings.listwise_neural_enabled = False
    settings.retrieval_listwise_enabled = False

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        report = run_eval_suite_sync(
            suite_dir,
            db_path=Path(tmp) / "eval.db",
            mode=args.mode,
            disabled_channels={"exact_code", "zoekt", "dense"},
        )

        current = {
            "avg_file_recall": round(report.avg_file_recall, 4),
            "avg_file_precision": round(report.avg_file_precision, 4),
            "avg_file_ndcg": round(report.avg_file_ndcg, 4),
            "avg_symbol_recall": round(report.avg_symbol_recall, 4),
            "avg_symbol_precision": round(report.avg_symbol_precision, 4),
            "avg_symbol_mrr": round(report.avg_symbol_mrr, 4),
            "avg_exclusion_respect": round(report.avg_exclusion_respect, 4),
            "case_count": report.case_count,
        }
        print("current:", json.dumps(current, indent=2))

        if args.write_baseline or not baseline_path.is_file():
            baseline_path.write_text(json.dumps(current, indent=2) + "\n", encoding="utf-8")
            print(f"Wrote baseline to {baseline_path}")
            return 0

        baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
        regressions: list[str] = []
        for key in CORE_METRICS:
            if key not in baseline:
                continue
            delta = float(current.get(key, 0.0)) - float(baseline.get(key, 0.0))
            if delta < -args.threshold:
                regressions.append(
                    f"{key}: {baseline[key]:.4f} → {current[key]:.4f} (Δ={delta:.4f})"
                )

        if regressions:
            print("EVAL REGRESSION DETECTED:")
            for line in regressions:
                print(" -", line)
            return 1

        print("Eval gate passed (within threshold).")
        return 0


if __name__ == "__main__":
    sys.exit(main())
