"""ClarEval-style metrics for Feature Compass (not RAG eval_gate metrics).

Run from backend/:

  python scripts/planning_eval.py
  python scripts/planning_eval.py --actual path/to/ledger.json

Self-check scores each gold CHANGE SET against itself (recall=1) and checks
CREATE analog / MODIFY validity against indexed_files in the fixture.

Pass --actual with expand ledgers (JSON object or directory keyed by fixture id)
to score real Compass output instead of gold-vs-gold.

"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

DEFAULT_SUITE = (
    Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "planning_suite"
)


def load_suite(suite_dir: Path) -> list[dict[str, Any]]:
    cases = []
    for path in sorted(suite_dir.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        data["_path"] = str(path)
        cases.append(data)
    return cases


def _norm(path: str) -> str:
    return (path or "").replace("\\", "/").strip()


def _entry_path(entry: Any) -> str:
    if isinstance(entry, str):
        return _norm(entry)
    if isinstance(entry, dict):
        return _norm(str(entry.get("path") or ""))
    return ""


def _bucket_paths(cs: dict[str, Any], bucket: str) -> set[str]:
    return {p for e in (cs.get(bucket) or []) if (p := _entry_path(e))}


def _all_paths(cs: dict[str, Any]) -> set[str]:
    out: set[str] = set()
    for bucket in ("modify", "create", "wire", "read"):
        out |= _bucket_paths(cs, bucket)
    return out


def _change_set(blob: dict[str, Any]) -> dict[str, Any]:
    if isinstance(blob.get("task_ledger"), dict):
        return blob["task_ledger"].get("change_set") or {}
    return blob.get("change_set") or blob.get("gold_change_set") or {}


def _task_ledger(blob: dict[str, Any]) -> dict[str, Any]:
    if isinstance(blob.get("task_ledger"), dict):
        return blob["task_ledger"]
    return blob


def modify_path_validity(cs: dict[str, Any], indexed: set[str]) -> float:
    modify = _bucket_paths(cs, "modify") | _bucket_paths(cs, "wire") | _bucket_paths(cs, "read")
    if not modify:
        return 1.0
    ok = sum(1 for p in modify if p in indexed)
    return ok / len(modify)


def create_analog_rate(cs: dict[str, Any], indexed: set[str], no_analog: set[str]) -> float:
    creates = list(cs.get("create") or [])
    if not creates:
        return 1.0
    ok = 0
    for entry in creates:
        path = _entry_path(entry)
        analog = _norm(str(entry.get("pattern_from") or "")) if isinstance(entry, dict) else ""
        if analog and analog in indexed:
            ok += 1
        elif path in no_analog:
            ok += 1
    return ok / len(creates)


def file_recall(gold_cs: dict[str, Any], actual_cs: dict[str, Any]) -> float:
    gold = _all_paths(gold_cs)
    if not gold:
        return 1.0
    actual = _all_paths(actual_cs)
    return len(gold & actual) / len(gold)


def fanout_respect(actual_cs: dict[str, Any], query: str) -> float:
    blob = (query or "").lower()
    if not any(p in blob for p in ("don't edit every", "do not edit every", "not every", "individually")):
        return 1.0
    from collections import defaultdict
    from pathlib import Path

    modify = _bucket_paths(actual_cs, "modify")
    by_dir: dict[str, list[str]] = defaultdict(list)
    for path in modify:
        by_dir[str(Path(path).parent).replace("\\", "/")].append(path)
    for paths in by_dir.values():
        if len(paths) > 1:
            return 0.0
    return 1.0


def no_generated_modify(actual_cs: dict[str, Any]) -> float:
    modify = _bucket_paths(actual_cs, "modify")
    for path in modify:
        low = path.lower()
        if "/+types/" in low or "react-router/types/" in low:
            return 0.0
    return 1.0


def critic_clean(actual_blob: dict[str, Any]) -> float:
    tl = _task_ledger(actual_blob)
    if tl.get("prompt_critic_passed") is False:
        return 0.0
    if str(actual_blob.get("status") or "") == "failed":
        return 0.0
    return 1.0


def _concerns_asked(actual: dict[str, Any]) -> set[str]:
    tl = _task_ledger(actual)
    asked: set[str] = set()
    for q in tl.get("pending_questions") or actual.get("questions") or []:
        if isinstance(q, dict):
            asked.add(str(q.get("id") or "").lower())
            asked.add(str(q.get("header") or "").lower())
            asked.add(str(q.get("question") or "").lower())
        else:
            asked.add(str(q).lower())
    for log in tl.get("answer_log") or []:
        asked.add(str(log.get("question_id") or "").lower())
        asked.add(str(log.get("implies") or "").lower())
    return {a for a in asked if a}


def questions_respect_rejected(actual: dict[str, Any], rejected: list[str]) -> bool:
    asked = " ".join(_concerns_asked(actual))
    for concern in rejected:
        c = concern.lower()
        if c and c in asked:
            return False
    return True


def key_question_coverage(
    gold_concerns: list[str],
    actual: dict[str, Any],
    *,
    repo_decided: list[str],
) -> float:
    if not gold_concerns:
        return 1.0
    asked = " ".join(_concerns_asked(actual))
    covered = 0
    for concern in gold_concerns:
        c = concern.lower()
        if c in asked or any(tok in asked for tok in c.split() if len(tok) > 3):
            covered += 1
            continue
        if c in {r.lower() for r in repo_decided}:
            covered += 1
    return covered / len(gold_concerns)


def exclude_paths_respected(actual_cs: dict[str, Any], exclude: set[str]) -> float:
    if not exclude:
        return 1.0
    touched = _all_paths(actual_cs)
    bad = touched & exclude
    return 0.0 if bad else 1.0


def centralized_has_create(actual_blob: dict[str, Any], actual_cs: dict[str, Any]) -> float:
    from app.planning.semantic_parse import parse_semantic_block

    sp = parse_semantic_block({"semantic_parse": (actual_blob.get("progress") or {}).get("semantic_parse")})
    if sp.decision_pattern.kind != "centralized_create":
        return 1.0
    return 1.0 if _bucket_paths(actual_cs, "create") else 0.0


def decision_pattern_match(actual_blob: dict[str, Any], gold_pattern: dict[str, Any] | None) -> float:
    if not gold_pattern:
        return 1.0
    from app.planning.semantic_parse import parse_semantic_block

    expected = str(gold_pattern.get("kind") or "")
    if not expected:
        return 1.0
    sp = parse_semantic_block({"semantic_parse": (actual_blob.get("progress") or {}).get("semantic_parse")})
    return 1.0 if sp.decision_pattern.kind == expected else 0.0


def min_three_options(actual: dict[str, Any]) -> float:
    tl = _task_ledger(actual)
    questions = tl.get("pending_questions") or actual.get("questions") or []
    if not questions:
        return 1.0
    for q in questions:
        if not isinstance(q, dict):
            continue
        product = [o for o in (q.get("options") or []) if str(o.get("id") or "") != "regenerate"]
        if len(product) < 3:
            return 0.0
    return 1.0


def wire_recall(gold_cs: dict[str, Any], actual_cs: dict[str, Any]) -> float:
    gold = _bucket_paths(gold_cs, "wire")
    if not gold:
        return 1.0
    actual = _bucket_paths(actual_cs, "wire")
    return len(gold & actual) / len(gold)


def score_case(gold: dict[str, Any], actual: dict[str, Any] | None = None) -> dict[str, Any]:
    indexed = {_norm(p) for p in gold.get("indexed_files") or []}
    gold_cs = gold.get("gold_change_set") or {}
    actual_blob = actual or gold
    actual_cs = _change_set(actual_blob)
    if actual is None:
        actual_cs = gold_cs
    tl = _task_ledger(actual_blob)
    no_analog: set[str] = set()
    for fact in tl.get("facts") or []:
        claim = str(fact.get("claim") or "")
        if claim.startswith("no_analog:"):
            no_analog.add(_norm(claim.split(":", 1)[1]))
    round_count = int((actual_blob.get("round") if actual else gold.get("expected_outer_turns")) or 0)
    asked_ok = questions_respect_rejected(
        actual_blob if actual else {"pending_questions": [], "answer_log": []},
        list(gold.get("repo_decided_concerns") or []),
    )
    sp_fixture = gold.get("semantic_parse_fixture") or {}
    exclude = {_norm(p) for p in ((sp_fixture.get("grounding") or {}).get("exclude_paths") or []) if _norm(p)}
    dp_fixture = sp_fixture.get("decision_pattern") if isinstance(sp_fixture.get("decision_pattern"), dict) else {}
    return {
        "id": gold.get("id"),
        "modify_path_validity": round(modify_path_validity(actual_cs, indexed), 4),
        "create_analog_or_no_analog": round(create_analog_rate(actual_cs, indexed, no_analog), 4),
        "wire_recall": round(wire_recall(gold_cs, actual_cs), 4),
        "file_recall": round(file_recall(gold_cs, actual_cs), 4),
        "fanout_respect": round(fanout_respect(actual_cs, str(gold.get("query") or "")), 4),
        "no_generated_modify": round(no_generated_modify(actual_cs), 4),
        "critic_clean": round(critic_clean(actual_blob if actual else {}), 4),
        "exclude_paths_respected": round(exclude_paths_respected(actual_cs, exclude), 4),
        "centralized_has_create": round(
            centralized_has_create(actual_blob if actual else {}, actual_cs),
            4,
        ),
        "decision_pattern_match": round(
            decision_pattern_match(actual_blob if actual else {}, dp_fixture),
            4,
        ),
        "min_three_options": round(min_three_options(actual_blob if actual else {}), 4),
        "questions_respect_rejected": asked_ok,
        "key_question_coverage": round(
            key_question_coverage(
                list(gold.get("gold_question_concerns") or []),
                actual_blob if actual else {
                    "pending_questions": [
                        {"question": c, "id": c, "header": c} for c in gold.get("gold_question_concerns") or []
                    ]
                },
                repo_decided=list(gold.get("repo_decided_concerns") or []),
            ),
            4,
        ),
        "outer_turns": round_count,
        "expected_outer_turns": gold.get("expected_outer_turns"),
        "latency_ms": float((actual_blob if actual else {}).get("latency_ms") or 0),
    }


def aggregate(rows: list[dict[str, Any]]) -> dict[str, Any]:
    if not rows:
        return {}
    n = len(rows)
    return {
        "case_count": n,
        "avg_modify_path_validity": round(sum(r["modify_path_validity"] for r in rows) / n, 4),
        "avg_create_analog": round(sum(r["create_analog_or_no_analog"] for r in rows) / n, 4),
        "avg_wire_recall": round(sum(r.get("wire_recall", 1.0) for r in rows) / n, 4),
        "avg_file_recall": round(sum(r["file_recall"] for r in rows) / n, 4),
        "avg_fanout_respect": round(sum(r.get("fanout_respect", 1.0) for r in rows) / n, 4),
        "avg_no_generated_modify": round(sum(r.get("no_generated_modify", 1.0) for r in rows) / n, 4),
        "avg_critic_clean": round(sum(r.get("critic_clean", 1.0) for r in rows) / n, 4),
        "avg_exclude_paths_respected": round(sum(r.get("exclude_paths_respected", 1.0) for r in rows) / n, 4),
        "avg_centralized_has_create": round(sum(r.get("centralized_has_create", 1.0) for r in rows) / n, 4),
        "avg_decision_pattern_match": round(sum(r.get("decision_pattern_match", 1.0) for r in rows) / n, 4),
        "avg_min_three_options": round(sum(r.get("min_three_options", 1.0) for r in rows) / n, 4),
        "p95_latency_ms": round(
            sorted(r.get("latency_ms") or 0 for r in rows)[max(0, int(n * 0.95) - 1)] if n else 0,
            2,
        ),
        "avg_key_question_coverage": round(sum(r["key_question_coverage"] for r in rows) / n, 4),
        "avg_outer_turns": round(sum(r["outer_turns"] for r in rows) / n, 4),
        "all_questions_respect_rejected": all(r["questions_respect_rejected"] for r in rows),
        "cases": rows,
    }


def main() -> int:
    backend_root = Path(__file__).resolve().parents[1]
    if str(backend_root) not in sys.path:
        sys.path.insert(0, str(backend_root))
    parser = argparse.ArgumentParser(description="Feature Compass planning eval (ClarEval-style)")
    parser.add_argument("--suite", default=str(DEFAULT_SUITE))
    parser.add_argument("--actual", default=None, help="JSON object or dir of ledgers keyed by fixture id")
    parser.add_argument("--self-check", action="store_true", help="Score gold vs gold (CI smoke)")
    parser.add_argument("--gate", action="store_true", help="Exit non-zero if quality metrics below threshold")
    args = parser.parse_args()
    suite = load_suite(Path(args.suite))
    if not suite:
        print("no fixtures in", args.suite, file=sys.stderr)
        return 1
    actuals: dict[str, dict[str, Any]] = {}
    if args.actual:
        p = Path(args.actual)
        if p.is_dir():
            for f in p.glob("*.json"):
                actuals[f.stem] = json.loads(f.read_text(encoding="utf-8"))
        else:
            blob = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(blob, dict) and "id" in blob:
                actuals[str(blob["id"])] = blob
            elif isinstance(blob, dict):
                actuals.update(blob)
    rows = []
    for gold in suite:
        actual = None if (args.self_check or not actuals) else actuals.get(str(gold.get("id")))
        if actual is None and not args.self_check and not actuals:
            actual = None  # gold vs gold smoke
        rows.append(score_case(gold, actual))
    report = aggregate(rows)
    print(json.dumps(report, indent=2))
    if report.get("avg_modify_path_validity", 0) < 1.0 and (args.self_check or not actuals):
        return 1
    if not report.get("all_questions_respect_rejected", True):
        return 1
    if args.gate and actuals:
        if report.get("avg_fanout_respect", 0) < 1.0:
            return 1
        if report.get("avg_no_generated_modify", 0) < 1.0:
            return 1
        if report.get("avg_critic_clean", 0) < 1.0:
            return 1
        if report.get("avg_exclude_paths_respected", 0) < 1.0:
            return 1
        if report.get("avg_centralized_has_create", 0) < 1.0:
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
