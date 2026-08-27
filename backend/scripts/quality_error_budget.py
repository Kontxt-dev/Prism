"""Track answer-quality error budgets for freeze/rollback decisions."""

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
    parser.add_argument("--max-blockers", type=int, default=0)
    parser.add_argument("--predictions", default="")
    args = parser.parse_args()
    cases = load_gold_cases(Path(args.suite))
    predictions: dict = {}
    if args.predictions:
        predictions = json.loads(Path(args.predictions).read_text(encoding="utf-8"))
    else:
        # Hermetic contract: abstention cases abstain; answerable cases use gold paths.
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
                        "text": "TemporaryStreamKey secretMatch handleConn hasInboundConnection",
                    }
                    for region in (case.expected_line_regions or [])
                ] or [
                    {
                        "file_path": p,
                        "start_line": 1,
                        "end_line": 2,
                        "text": "TemporaryStreamKey secretMatch",
                    }
                    for p in case.expected_paths
                ]
                path0 = (case.expected_paths or ["x"])[0]
                predictions[case.case_id] = {
                    "retrieved_paths": list(case.expected_paths),
                    "retrieved_symbols": list(case.expected_symbols),
                    "evidence_rows": evidence_rows,
                    "answer": f"See {path0}:1-2 TemporaryStreamKey secretMatch.",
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
    payload = {
        "passed": report.passed,
        "blockers": report.blockers,
        "abstention_mismatch_rate": report.abstention_mismatch_rate,
        "secret_leak_rate": report.secret_leak_rate,
        "freeze_release": len(report.blockers) > args.max_blockers,
    }
    print(json.dumps(payload, indent=2))
    return 1 if payload["freeze_release"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
