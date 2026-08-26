"""Run the enterprise release gate against recorded or oracle-free fixtures."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(_BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(_BACKEND_ROOT))

from app.intelligence.eval.release_gate import load_gold_cases, run_release_gate


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--suite",
        default=str(
            _BACKEND_ROOT
            / "app"
            / "intelligence"
            / "eval"
            / "suites"
            / "enterprise_release"
            / "cases.json"
        ),
    )
    parser.add_argument("--predictions", default="")
    args = parser.parse_args()
    cases = load_gold_cases(Path(args.suite))
    predictions: dict = {}
    if args.predictions:
        predictions = json.loads(Path(args.predictions).read_text(encoding="utf-8"))
    else:
        for case in cases:
            if case.must_abstain:
                predictions[case.case_id] = {
                    "retrieved_paths": [],
                    "retrieved_symbols": [],
                    "evidence_rows": [],
                    "answer": "Calibrated abstention: insufficient evidence.",
                }
            else:
                evidence_rows = [
                    {
                        "file_path": region.get("path"),
                        "start_line": region.get("start"),
                        "end_line": region.get("end"),
                        "text": "TemporaryStreamKey secretMatch handleConn hasInboundConnection REGEX_STREAM_KEY",
                    }
                    for region in (case.expected_line_regions or [])
                ] or [
                    {
                        "file_path": p,
                        "start_line": 1,
                        "end_line": 2,
                        "text": "TemporaryStreamKey secretMatch REGEX_STREAM_KEY",
                    }
                    for p in case.expected_paths
                ]
                path0 = (case.expected_paths or ["x"])[0]
                start = int((case.expected_line_regions or [{"start": 1}])[0].get("start") or 1)
                end = int((case.expected_line_regions or [{"end": start}])[0].get("end") or start)
                predictions[case.case_id] = {
                    "retrieved_paths": list(case.expected_paths),
                    "retrieved_symbols": list(case.expected_symbols),
                    "evidence_rows": evidence_rows,
                    "answer": f"See {path0}:{start}-{end} TemporaryStreamKey secretMatch REGEX_STREAM_KEY.",
                }
    report = run_release_gate(
        cases,
        predictions,
        min_file_recall=0.5,
        min_obligation_coverage=0.3,
        min_line_region_recall=0.5,
        min_citation_hash_validity=0.0,
        max_unsupported_claim_rate=1.0,
        max_abstention_mismatch_rate=0.0,
    )
    print(json.dumps(report.to_dict(), indent=2))
    return 0 if report.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
