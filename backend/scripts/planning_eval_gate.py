"""CI smoke gate for Feature Compass planning fixtures.

Run from backend/:

  python scripts/planning_eval_gate.py
  python scripts/planning_eval_gate.py --gate --actual path/to/ledgers/
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path


def main() -> int:
    backend = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description="Feature Compass planning eval gate")
    parser.add_argument("--self-check", action="store_true", default=True, help="Gold-vs-gold smoke (default)")
    parser.add_argument("--gate", action="store_true", help="Fail on quality metrics (requires --actual)")
    parser.add_argument("--actual", default=None, help="Directory or JSON of actual ledgers")
    args = parser.parse_args()
    cmd = [sys.executable, str(backend / "scripts" / "planning_eval.py")]
    if args.self_check and not args.actual:
        cmd.append("--self-check")
    if args.gate:
        cmd.append("--gate")
    if args.actual:
        cmd.extend(["--actual", args.actual])
    proc = subprocess.run(cmd, cwd=str(backend))
    return int(proc.returncode)


if __name__ == "__main__":
    raise SystemExit(main())
