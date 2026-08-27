"""CLI: python -m app.intelligence.eval.run --suite <dir> [--write-baseline]"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

from app.infrastructure.qdrant_client import init_vector_store
from app.intelligence.eval.compare import compare_reports, load_baseline, save_baseline
from app.intelligence.eval.runner import run_eval_suite_sync


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Prism Phase E offline eval suite")
    parser.add_argument(
        "--suite",
        type=Path,
        required=True,
        help="Path to eval suite directory (cases.json + src/)",
    )
    parser.add_argument("--mode", default="lexical", choices=["lexical", "hybrid", "semantic"])
    parser.add_argument(
        "--disable-channels",
        default="",
        help="Comma-separated channel names to disable (exact,path,lexical,bm25,sparse,dense,graph,zoekt,map)",
    )
    parser.add_argument(
        "--weights",
        default="",
        help="Comma-separated channel weights, e.g. exact=1.0,path=0.7,dense=1.3",
    )
    parser.add_argument(
        "--ablate",
        action="store_true",
        help="Run single-channel ablations and print deltas versus baseline",
    )
    parser.add_argument("--baseline", type=Path, default=None, help="Baseline JSON to compare")
    parser.add_argument(
        "--write-baseline",
        type=Path,
        default=None,
        help="Write current aggregate metrics to this baseline path",
    )
    parser.add_argument("--tolerance", type=float, default=0.02)
    parser.add_argument("--json", action="store_true", help="Print full report JSON")
    args = parser.parse_args(argv)

    init_vector_store()

    disabled_channels = {c.strip().lower() for c in args.disable_channels.split(",") if c.strip()}
    # Accept both legacy "sparse" and honest "bm25" names.
    if "bm25" in disabled_channels:
        disabled_channels.add("sparse")
    if "sparse" in disabled_channels:
        disabled_channels.add("bm25")

    channel_weights = None
    if args.weights:
        channel_weights = {}
        for part in args.weights.split(","):
            if "=" not in part:
                continue
            name, value = part.split("=", 1)
            try:
                key = name.strip()
                weight = float(value)
                channel_weights[key] = weight
                if key == "bm25":
                    channel_weights["sparse"] = weight
                elif key == "sparse":
                    channel_weights["bm25"] = weight
            except ValueError:
                continue

    with tempfile.TemporaryDirectory(prefix="prism-eval-") as tmp:
        report = run_eval_suite_sync(
            args.suite,
            db_path=Path(tmp) / "eval.db",
            mode=args.mode,
            disabled_channels=disabled_channels,
            channel_weights=channel_weights,
        )

        if args.write_baseline:
            save_baseline(args.write_baseline, report)
            print(f"wrote baseline {args.write_baseline}")

        print(
            f"suite={report.suite_name} v{report.suite_version} cases={report.case_count} "
            f"P@k={report.avg_symbol_precision:.3f} R@k={report.avg_symbol_recall:.3f} "
            f"MRR={report.avg_symbol_mrr:.3f} fileR={report.avg_file_recall:.3f} "
            f"classAcc={report.class_accuracy:.3f}"
        )
        for qc, stats in sorted(report.by_class.items()):
            print(
                f"  {qc}: n={int(stats['count'])} "
                f"symR={stats['symbol_recall']:.3f} fileR={stats['file_recall']:.3f} "
                f"mrr={stats['mrr']:.3f} classAcc={stats['class_accuracy']:.3f}"
            )

        if args.json:
            print(json.dumps(report.to_dict(), indent=2))

        if args.ablate:
            ablation_channels = ["exact", "path", "lexical", "sparse", "dense", "graph", "zoekt", "map"]
            print("Ablations:")
            for channel in ablation_channels:
                ablated = run_eval_suite_sync(
                    args.suite,
                    db_path=Path(tmp) / f"eval_{channel}.db",
                    mode=args.mode,
                    disabled_channels={*disabled_channels, channel},
                    channel_weights=channel_weights,
                )
                label = "bm25" if channel == "sparse" else channel
                print(
                    f"  -{label}: "
                    f"ΔP@k={ablated.avg_symbol_precision - report.avg_symbol_precision:+.3f} "
                    f"ΔR@k={ablated.avg_symbol_recall - report.avg_symbol_recall:+.3f} "
                    f"ΔMRR={ablated.avg_symbol_mrr - report.avg_symbol_mrr:+.3f} "
                    f"ΔfileR={ablated.avg_file_recall - report.avg_file_recall:+.3f} "
                    f"ΔclassAcc={ablated.class_accuracy - report.class_accuracy:+.3f}"
                )

        exit_code = 0
        if args.baseline and args.baseline.is_file():
            baseline = load_baseline(args.baseline)
            cmp = compare_reports(baseline, report, abs_tolerance=args.tolerance)
            print(cmp.summary())
            if not cmp.ok:
                exit_code = 1

    return exit_code


if __name__ == "__main__":
    sys.exit(main())
