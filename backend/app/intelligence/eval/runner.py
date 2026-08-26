"""Offline eval runner producing aggregate localization metrics."""

from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from app.intelligence.chunks import build_chunks_for_symbols
from app.intelligence.eval.dataset import EvalCase, EvalSuite, load_eval_suite
from app.intelligence.query_classify import classify_query
from app.intelligence.recall_metrics import (
    exclusion_respect_rate,
    mean_reciprocal_rank,
    ndcg_at_k,
    precision_at_k,
    recall_at_k,
)
from app.intelligence.repository import IntelligenceRepository
from app.intelligence.services import IngestService, QueryService, ScanService
from app.intelligence.store import IntelligenceStore


@dataclass
class CaseResult:
    case_id: str
    query: str
    query_class: str
    predicted_class: str
    class_match: bool
    k: int
    symbol_precision: float
    symbol_recall: float
    symbol_mrr: float
    file_recall: float
    file_precision: float = 0.0
    file_ndcg: float = 0.0
    exclusion_respect: float = 1.0
    retrieved_symbols: list[str] = field(default_factory=list)
    retrieved_paths: list[str] = field(default_factory=list)


@dataclass
class EvalReport:
    suite_name: str
    suite_version: str
    mode: str
    case_count: int
    avg_symbol_precision: float
    avg_symbol_recall: float
    avg_symbol_mrr: float
    avg_file_recall: float
    class_accuracy: float
    disabled_channels: list[str] = field(default_factory=list)
    avg_file_precision: float = 0.0
    avg_file_ndcg: float = 0.0
    avg_exclusion_respect: float = 1.0
    by_class: dict[str, dict[str, float]] = field(default_factory=dict)
    cases: list[CaseResult] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "suite_name": self.suite_name,
            "suite_version": self.suite_version,
            "mode": self.mode,
            "disabled_channels": self.disabled_channels,
            "case_count": self.case_count,
            "avg_symbol_precision": self.avg_symbol_precision,
            "avg_symbol_recall": self.avg_symbol_recall,
            "avg_symbol_mrr": self.avg_symbol_mrr,
            "avg_file_recall": self.avg_file_recall,
            "avg_file_precision": self.avg_file_precision,
            "avg_file_ndcg": self.avg_file_ndcg,
            "avg_exclusion_respect": self.avg_exclusion_respect,
            "class_accuracy": self.class_accuracy,
            "by_class": self.by_class,
            "cases": [asdict(c) for c in self.cases],
        }


class EvalRunner:
    def __init__(self, repository: IntelligenceRepository, project_id: str) -> None:
        self._repo = repository
        self._project_id = project_id
        self._query = QueryService(repository)

    @classmethod
    async def index_suite_src(
        cls,
        *,
        suite: EvalSuite,
        db_path: Path,
    ) -> tuple[str, IntelligenceRepository]:
        if suite.root_src is None or not suite.root_src.is_dir():
            raise FileNotFoundError("Eval suite has no src/ directory to index")
        store = IntelligenceStore(db_path)
        repo = IntelligenceRepository(store)
        project_id = str(uuid4())
        repo.ensure_project(project_id)
        payload = ScanService().build_index_payload(
            project_id=project_id,
            root_path=str(suite.root_src),
        )
        chunks = build_chunks_for_symbols(
            project_id=project_id,
            symbols=payload["symbols"],
            language_by_path={f["path"]: f.get("language") for f in payload["files"]},
            file_sources=payload.get("file_sources"),
            source_stream_by_path={f["path"]: f.get("source_stream") for f in payload["files"]},
        )
        repo.apply_batch(
            project_id=project_id,
            batch_seq=1,
            merkle_root=payload["merkle_root"],
            index_generation=1,
            status="ready_structural",
            deleted_paths=[],
            deleted_symbol_ids=[],
            renames=[],
            files=payload["files"],
            symbols=payload["symbols"],
            edges=payload["edges"],
            chunks=chunks,
            replace_snapshot=True,
        )

        ingest = IngestService(repo)
        project_uuid = UUID(project_id)
        await ingest._apply_symbol_vectors(
            project_uuid, repo.list_active_symbols_detailed(project_id), []
        )
        await ingest._upsert_code_chunk_vectors(
            project_uuid, repo.list_active_code_chunks(project_id)
        )
        return project_id, repo

    async def evaluate_case(
        self,
        case: EvalCase,
        *,
        mode: str = "lexical",
        disabled_channels: set[str] | None = None,
        channel_weights: dict[str, float] | None = None,
    ) -> CaseResult:
        predicted = classify_query(case.query)
        hits = await self._query.search(
            UUID(self._project_id),
            case.query,
            limit=case.k,
            mode=mode,
            disabled_channels=disabled_channels,
            channel_weights=channel_weights,
        )
        symbols = [h["qualified_name"] for h in hits]
        paths = [h["file_path"] for h in hits]

        symbol_precision = (
            precision_at_k(symbols, list(case.expected_qualified_names), case.k)
            if case.expected_qualified_names
            else 1.0
        )
        symbol_recall = (
            recall_at_k(symbols, list(case.expected_qualified_names), case.k)
            if case.expected_qualified_names
            else 1.0
        )
        symbol_mrr = (
            mean_reciprocal_rank(symbols, list(case.expected_qualified_names))
            if case.expected_qualified_names
            else 1.0
        )
        file_recall = (
            recall_at_k(paths, list(case.expected_paths), case.k) if case.expected_paths else 1.0
        )
        file_precision = (
            precision_at_k(paths, list(case.expected_paths), case.k) if case.expected_paths else 1.0
        )
        file_ndcg = (
            ndcg_at_k(paths, list(case.expected_paths), case.k) if case.expected_paths else 1.0
        )
        excluded = list((case.meta or {}).get("excluded_terms") or [])
        excl_rate = exclusion_respect_rate(paths, excluded, k=case.k)

        return CaseResult(
            case_id=case.id,
            query=case.query,
            query_class=case.query_class,
            predicted_class=predicted.query_class.value,
            class_match=predicted.query_class.value == case.query_class,
            k=case.k,
            symbol_precision=symbol_precision,
            symbol_recall=symbol_recall,
            symbol_mrr=symbol_mrr,
            file_recall=file_recall,
            file_precision=file_precision,
            file_ndcg=file_ndcg,
            exclusion_respect=excl_rate,
            retrieved_symbols=symbols,
            retrieved_paths=paths,
        )

    async def evaluate_suite(
        self,
        suite: EvalSuite,
        *,
        mode: str = "lexical",
        disabled_channels: set[str] | None = None,
        channel_weights: dict[str, float] | None = None,
    ) -> EvalReport:
        results: list[CaseResult] = []
        for case in suite.cases:
            results.append(
                await self.evaluate_case(
                    case,
                    mode=mode,
                    disabled_channels=disabled_channels,
                    channel_weights=channel_weights,
                )
            )
        return _aggregate(suite, mode, results, disabled_channels=disabled_channels)


def _aggregate(
    suite: EvalSuite,
    mode: str,
    results: list[CaseResult],
    *,
    disabled_channels: set[str] | None = None,
) -> EvalReport:
    if not results:
        return EvalReport(
            suite_name=suite.name,
            suite_version=suite.version,
            mode=mode,
            case_count=0,
            avg_symbol_precision=0.0,
            avg_symbol_recall=0.0,
            avg_symbol_mrr=0.0,
            avg_file_recall=0.0,
            class_accuracy=0.0,
        )

    def avg(attr: str) -> float:
        return sum(getattr(r, attr) for r in results) / len(results)

    by_class: dict[str, dict[str, float]] = {}
    classes = sorted({r.query_class for r in results})
    for qc in classes:
        subset = [r for r in results if r.query_class == qc]
        by_class[qc] = {
            "count": float(len(subset)),
            "symbol_recall": sum(r.symbol_recall for r in subset) / len(subset),
            "file_recall": sum(r.file_recall for r in subset) / len(subset),
            "mrr": sum(r.symbol_mrr for r in subset) / len(subset),
            "class_accuracy": sum(1.0 for r in subset if r.class_match) / len(subset),
        }

    return EvalReport(
        suite_name=suite.name,
        suite_version=suite.version,
        mode=mode,
        disabled_channels=sorted(disabled_channels or []),
        case_count=len(results),
        avg_symbol_precision=avg("symbol_precision"),
        avg_symbol_recall=avg("symbol_recall"),
        avg_symbol_mrr=avg("symbol_mrr"),
        avg_file_recall=avg("file_recall"),
        avg_file_precision=avg("file_precision"),
        avg_file_ndcg=avg("file_ndcg"),
        avg_exclusion_respect=avg("exclusion_respect"),
        class_accuracy=sum(1.0 for r in results if r.class_match) / len(results),
        by_class=by_class,
        cases=results,
    )


async def run_eval_suite(
    suite_dir: Path | str,
    *,
    db_path: Path,
    mode: str = "lexical",
    disabled_channels: set[str] | None = None,
    channel_weights: dict[str, float] | None = None,
) -> EvalReport:
    suite = load_eval_suite(suite_dir)
    project_id, repo = await EvalRunner.index_suite_src(suite=suite, db_path=db_path)
    runner = EvalRunner(repo, project_id)
    return await runner.evaluate_suite(
        suite,
        mode=mode,
        disabled_channels=disabled_channels,
        channel_weights=channel_weights,
    )


def run_eval_suite_sync(
    suite_dir: Path | str,
    *,
    db_path: Path,
    mode: str = "lexical",
    disabled_channels: set[str] | None = None,
    channel_weights: dict[str, float] | None = None,
) -> EvalReport:
    return asyncio.run(
        run_eval_suite(
            suite_dir,
            db_path=db_path,
            mode=mode,
            disabled_channels=disabled_channels,
            channel_weights=channel_weights,
        )
    )
