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
    forbidden_paths: list[str] = field(default_factory=list)


@dataclass
class GateReport:
    suite: str
    case_count: int
    avg_file_recall: float
    avg_file_ndcg: float
    avg_symbol_mrr: float
    avg_obligation_coverage: float
    citation_hash_validity: float
    secret_leak_rate: float
    unsupported_claim_rate: float
    passed: bool
    blockers: list[str] = field(default_factory=list)
    cases: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def load_gold_cases(path: Path) -> list[GoldCase]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    return [GoldCase(**row) for row in raw["cases"]]


def evaluate_retrieval_case(
    case: GoldCase,
    retrieved_paths: list[str],
    retrieved_symbols: list[str],
    evidence_rows: list[dict[str, Any]],
    answer: str,
    *,
    k: int = 10,
) -> dict[str, Any]:
    plan = plan_obligations(case.query)
    coverage = obligation_coverage(plan, evidence_rows)
    report = verify_answer(
        answer=answer,
        evidence_rows=evidence_rows,
        missing_obligations=[m.get("id") or m.get("description") or "" for m in coverage.get("missing") or []],
    )
    leaked = [p for p in retrieved_paths if p in case.forbidden_paths]
    line_hits = 0
    for region in case.expected_line_regions:
        path = region.get("path")
        start = int(region.get("start") or 0)
        end = int(region.get("end") or start)
        for row in evidence_rows:
            rpath = row.get("file_path") or row.get("path")
            if rpath != path:
                continue
            rs = int(row.get("start_line") or 0)
            re_ = int(row.get("end_line") or rs)
            if rs <= end and re_ >= start:
                line_hits += 1
                break
    line_recall = (
        line_hits / len(case.expected_line_regions) if case.expected_line_regions else 1.0
    )
    return {
        "case_id": case.case_id,
        "file_recall": recall_at_k(retrieved_paths, case.expected_paths, k)
        if case.expected_paths
        else 1.0,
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
        "secret_leaks": leaked,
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
    max_secret_leak_rate: float = 0.0,
    min_citation_hash_validity: float = 1.0,
    max_unsupported_claim_rate: float = 0.01,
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
    citation_validity = avg("citation_precision")
    blockers: list[str] = []
    if avg("file_recall") < min_file_recall:
        blockers.append("file_recall")
    if avg("obligation_coverage") < min_obligation_coverage:
        blockers.append("obligation_coverage")
    if secret_leak_rate > max_secret_leak_rate:
        blockers.append("secret_leak")
    if citation_validity < min_citation_hash_validity:
        blockers.append("citation_hash")
    if unsupported_rate > max_unsupported_claim_rate:
        blockers.append("unsupported_claims")

    return GateReport(
        suite=suite,
        case_count=len(rows),
        avg_file_recall=avg("file_recall"),
        avg_file_ndcg=avg("file_ndcg"),
        avg_symbol_mrr=avg("symbol_mrr"),
        avg_obligation_coverage=avg("obligation_coverage"),
        citation_hash_validity=citation_validity,
        secret_leak_rate=secret_leak_rate,
        unsupported_claim_rate=unsupported_rate,
        passed=not blockers,
        blockers=blockers,
        cases=rows,
    )
