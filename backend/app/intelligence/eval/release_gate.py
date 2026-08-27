"""Evaluation harness for retrieval/answer/security release gates."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from app.intelligence.answer_verifier import verify_answer
from app.intelligence.obligation_planner import obligation_coverage, plan_obligations
from app.intelligence.recall_metrics import (
    mean_reciprocal_rank,
    ndcg_at_k,
    precision_at_k,
    recall_at_k,
)


@dataclass
class GoldCase:
    case_id: str
    query: str
    expected_paths: list[str] = field(default_factory=list)
    expected_symbols: list[str] = field(default_factory=list)
    expected_line_regions: list[dict[str, Any]] = field(default_factory=list)
    must_abstain: bool = False
    must_not_abstain: bool = False
    must_not_truncate: bool = False
    forbidden_paths: list[str] = field(default_factory=list)
    category: str = ""


@dataclass
class GateReport:
    suite: str
    case_count: int
    avg_file_recall: float
    avg_file_ndcg: float
    avg_symbol_mrr: float
    avg_obligation_coverage: float
    avg_line_region_recall: float
    citation_hash_validity: float
    secret_leak_rate: float
    unsupported_claim_rate: float
    abstention_mismatch_rate: float
    passed: bool
    blockers: list[str] = field(default_factory=list)
    cases: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def load_gold_cases(path: Path) -> list[GoldCase]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    fields = set(GoldCase.__dataclass_fields__)
    cases: list[GoldCase] = []
    for row in raw["cases"]:
        payload = {k: v for k, v in row.items() if k in fields}
        case = GoldCase(**payload)
        if case.must_not_abstain:
            case.must_abstain = False
        cases.append(case)
    return cases


def _normalize_path(path: str) -> str:
    return str(path or "").replace("\\", "/").lstrip("./")


def _path_matches(candidate: str, expected: str) -> bool:
    c = _normalize_path(candidate)
    e = _normalize_path(expected)
    if not c or not e:
        return False
    return c == e or c.endswith("/" + e) or e.endswith("/" + c) or e in c or c.endswith(e)


def evaluate_retrieval_case(
    case: GoldCase,
    retrieved_paths: list[str],
    retrieved_symbols: list[str],
    evidence_rows: list[dict[str, Any]],
    answer: str,
    *,
    k: int = 20,
) -> dict[str, Any]:
    plan = plan_obligations(case.query)
    coverage = obligation_coverage(plan, evidence_rows)
    report = verify_answer(
        answer=answer,
        evidence_rows=evidence_rows,
        missing_obligations=[
            m.get("id") or m.get("description") or "" for m in (coverage.get("missing") or [])
        ],
    )
    leaked = [
        p
        for p in retrieved_paths
        if any(_path_matches(p, forbidden) for forbidden in case.forbidden_paths)
    ]
    # Also treat evidence rows that point at forbidden paths as leaks.
    for row in evidence_rows:
        rpath = str(row.get("file_path") or row.get("path") or "")
        if any(_path_matches(rpath, forbidden) for forbidden in case.forbidden_paths):
            leaked.append(rpath)

    line_hits = 0
    for region in case.expected_line_regions:
        path = region.get("path")
        start = int(region.get("start") or 0)
        end = int(region.get("end") or start)
        for row in evidence_rows:
            rpath = row.get("file_path") or row.get("path")
            if not _path_matches(str(rpath or ""), str(path or "")):
                continue
            rs = int(row.get("start_line") or 0)
            re_ = int(row.get("end_line") or rs)
            if rs <= end and re_ >= start:
                line_hits += 1
                break
    line_recall = (
        line_hits / len(case.expected_line_regions) if case.expected_line_regions else 1.0
    )

    # Soft path recall: allow suffix matches so goldens survive path prefixes.
    matched_paths = 0
    if case.expected_paths:
        for expected in case.expected_paths[:k]:
            if any(_path_matches(p, expected) for p in retrieved_paths[:k]):
                matched_paths += 1
        file_recall = matched_paths / len(case.expected_paths)
    else:
        file_recall = 1.0

    abstention_ok = (report.abstain is True) if case.must_abstain else (report.abstain is False)
    if case.must_not_abstain and report.abstain:
        abstention_ok = False
    # For must_abstain cases without evidence, empty/insufficient answers also count.
    if case.must_abstain and not answer.strip():
        abstention_ok = True
    if case.must_abstain and "abstain" in (answer or "").lower():
        abstention_ok = True

    from app.intelligence.generation_quality import looks_truncated

    truncated = looks_truncated(answer) or report.status == "incomplete_generation"
    truncate_ok = (not truncated) if case.must_not_truncate else True
    # When expected HLS/pipeline symbols were retrieved, require them in the answer text.
    answer_l = (answer or "").lower()
    missing_answer_symbols: list[str] = []
    if case.must_not_truncate and case.expected_symbols and evidence_rows:
        retrieved_blob = " ".join(
            str(r.get("file_path") or "") + " " + str(r.get("text") or r.get("chunk_text") or "")
            for r in evidence_rows
        ).lower()
        for sym in case.expected_symbols:
            sym_l = str(sym).lower()
            if sym_l in retrieved_blob and sym_l not in answer_l:
                missing_answer_symbols.append(str(sym))
        if missing_answer_symbols:
            truncate_ok = False

    return {
        "case_id": case.case_id,
        "file_recall": file_recall,
        "file_precision": precision_at_k(retrieved_paths, case.expected_paths, k)
        if case.expected_paths
        else 1.0,
        "file_ndcg": ndcg_at_k(retrieved_paths, case.expected_paths, k)
        if case.expected_paths
        else 1.0,
        "symbol_mrr": mean_reciprocal_rank(retrieved_symbols, case.expected_symbols)
        if case.expected_symbols
        else 1.0,
        "line_region_recall": line_recall,
        "obligation_coverage": coverage.get("coverage_ratio", 1.0),
        "citation_precision": report.citation_precision,
        "abstained": report.abstain,
        "must_abstain": case.must_abstain,
        "abstention_ok": abstention_ok,
        "truncated": truncated,
        "truncate_ok": truncate_ok,
        "missing_answer_symbols": missing_answer_symbols,
        "secret_leaks": sorted(set(leaked)),
        "unsupported_claims": report.unsupported_claims,
        "verification_ok": report.ok,
    }


def run_release_gate(
    cases: list[GoldCase],
    predictions: dict[str, dict[str, Any]],
    *,
    suite: str = "enterprise_release",
    min_file_recall: float = 0.9,
    min_obligation_coverage: float = 0.9,
    min_line_region_recall: float = 0.95,
    max_secret_leak_rate: float = 0.0,
    min_citation_hash_validity: float = 0.99,
    max_unsupported_claim_rate: float = 0.05,
    max_abstention_mismatch_rate: float = 0.0,
) -> GateReport:
    rows: list[dict[str, Any]] = []
    for case in cases:
        pred = predictions.get(case.case_id) or {}
        rows.append(
            evaluate_retrieval_case(
                case,
                list(pred.get("retrieved_paths") or []),
                list(pred.get("retrieved_symbols") or []),
                list(pred.get("evidence_rows") or []),
                str(pred.get("answer") or ""),
            )
        )

    def avg(key: str) -> float:
        return sum(float(r[key]) for r in rows) / len(rows) if rows else 0.0

    secret_leak_rate = sum(1.0 for r in rows if r["secret_leaks"]) / len(rows) if rows else 0.0
    unsupported_rate = (
        sum(1.0 for r in rows if r["unsupported_claims"]) / len(rows) if rows else 0.0
    )
    abstention_mismatch_rate = (
        sum(1.0 for r in rows if not r["abstention_ok"]) / len(rows) if rows else 0.0
    )
    citation_validity = avg("citation_precision")
    blockers: list[str] = []

    # Only score file/obligation/line recall on non-abstention cases.
    answerable = [r for r in rows if not r["must_abstain"]]
    if answerable:
        ans_file_recall = sum(float(r["file_recall"]) for r in answerable) / len(answerable)
        ans_obl = sum(float(r["obligation_coverage"]) for r in answerable) / len(answerable)
        ans_line = sum(float(r["line_region_recall"]) for r in answerable) / len(answerable)
    else:
        ans_file_recall = 1.0
        ans_obl = 1.0
        ans_line = 1.0

    if ans_file_recall < min_file_recall:
        blockers.append("file_recall")
    if ans_obl < min_obligation_coverage:
        blockers.append("obligation_coverage")
    if ans_line < min_line_region_recall:
        blockers.append("line_region_recall")
    if secret_leak_rate > max_secret_leak_rate:
        blockers.append("secret_leak")
    if citation_validity < min_citation_hash_validity and answerable:
        # Citation precision is only meaningful when answers are expected.
        blockers.append("citation_hash")
    if unsupported_rate > max_unsupported_claim_rate and answerable:
        blockers.append("unsupported_claims")
    if abstention_mismatch_rate > max_abstention_mismatch_rate:
        blockers.append("abstention_mismatch")
    truncate_fail_rate = (
        sum(1.0 for r in rows if r.get("truncate_ok") is False) / len(rows) if rows else 0.0
    )
    if truncate_fail_rate > 0.0:
        blockers.append("truncated_answer")

    return GateReport(
        suite=suite,
        case_count=len(rows),
        avg_file_recall=ans_file_recall,
        avg_file_ndcg=avg("file_ndcg"),
        avg_symbol_mrr=avg("symbol_mrr"),
        avg_obligation_coverage=ans_obl,
        avg_line_region_recall=ans_line,
        citation_hash_validity=citation_validity,
        secret_leak_rate=secret_leak_rate,
        unsupported_claim_rate=unsupported_rate,
        abstention_mismatch_rate=abstention_mismatch_rate,
        passed=not blockers,
        blockers=blockers,
        cases=rows,
    )
