"""Evaluation runner for measuring work recall and code retrieval quality."""

from __future__ import annotations

import statistics
import time
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.context.assembler import ContextAssembler
from app.core.logging import get_logger
from app.evaluation.schemas import EvalQuery, EvalReport, EvalResult
from app.work.recall.service import WorkRecallService

logger = get_logger(__name__)


class EvalRunner:
    """Runs evaluation queries and computes metrics."""

    def __init__(
        self,
        session: AsyncSession,
        assembler: ContextAssembler,
        work_recall_factory: callable,
    ):
        self._session = session
        self._assembler = assembler
        self._work_recall_factory = work_recall_factory

    async def run_eval_set(self, queries: list[EvalQuery]) -> EvalReport:
        """Run evaluation on a set of queries and return aggregate report."""
        results: list[EvalResult] = []

        for query in queries:
            try:
                result = await self._evaluate_query(query)
                results.append(result)
            except Exception as exc:
                logger.error(
                    "eval.query_failed",
                    query_id=query.id,
                    error=str(exc),
                )
                # Record failure as 0 scores
                results.append(
                    EvalResult(
                        query_id=query.id,
                        resolved_work_key=None,
                        anchor_correct=False,
                        anchor_confidence=0.0,
                        files_retrieved=[],
                        recall_at_5=0.0,
                        precision_at_1=0.0,
                        latency_ms=0.0,
                    )
                )

        return self._aggregate_results(results)

    async def _evaluate_query(self, query: EvalQuery) -> EvalResult:
        """Evaluate a single query."""
        start_ms = time.perf_counter() * 1000

        # 1. Resolve work anchor if gold exists
        resolved_work_key: str | None = None
        anchor_confidence = 0.0

        if query.gold_work_key:
            try:
                recall = self._work_recall_factory(self._session)
                snapshot = await recall.build_snapshot(
                    UUID(query.project_id),
                    user_id="eval",  # synthetic user
                    work_key=query.gold_work_key,
                    message=query.query,
                )
                resolved_work_key = snapshot.get("work_key")
                anchor_confidence = snapshot.get("overall_confidence", 0.0)
            except Exception as exc:
                logger.warning("eval.anchor_failed", query_id=query.id, error=str(exc))

        # 2. Run full context assembly
        try:
            assembled = await self._assembler.assemble(
                user_id=UUID("00000000-0000-0000-0000-000000000000"),  # eval user
                project_id=UUID(query.project_id),
                query=query.query,
                db_session=self._session,
                include_work=query.gold_work_key is not None,
            )
            symbols = assembled.symbols or []
            files_retrieved = list(
                set(s.get("file_path") for s in symbols if s.get("file_path"))
            )
        except Exception as exc:
            logger.error("eval.assemble_failed", query_id=query.id, error=str(exc))
            files_retrieved = []

        end_ms = time.perf_counter() * 1000
        latency_ms = end_ms - start_ms

        # 3. Compute metrics
        anchor_correct = (
            resolved_work_key == query.gold_work_key
            if query.gold_work_key
            else True  # N/A for code-only queries
        )

        recall_at_5 = self._compute_recall(query.gold_files, files_retrieved[:5])
        precision_at_1 = self._compute_precision(
            query.gold_files, files_retrieved[:1]
        )

        return EvalResult(
            query_id=query.id,
            resolved_work_key=resolved_work_key,
            anchor_correct=anchor_correct,
            anchor_confidence=anchor_confidence,
            files_retrieved=files_retrieved,
            recall_at_5=recall_at_5,
            precision_at_1=precision_at_1,
            latency_ms=latency_ms,
        )

    def _compute_recall(self, gold: list[str], retrieved: list[str]) -> float:
        """Compute recall@k: what fraction of gold files were retrieved."""
        if not gold:
            return 1.0
        gold_set = set(gold)
        retrieved_set = set(retrieved)
        hits = len(gold_set & retrieved_set)
        return hits / len(gold_set)

    def _compute_precision(self, gold: list[str], retrieved: list[str]) -> float:
        """Compute precision@k: what fraction of retrieved files are gold."""
        if not retrieved:
            return 0.0
        gold_set = set(gold)
        retrieved_set = set(retrieved)
        hits = len(gold_set & retrieved_set)
        return hits / len(retrieved_set)

    def _aggregate_results(self, results: list[EvalResult]) -> EvalReport:
        """Aggregate individual results into overall report."""
        if not results:
            return EvalReport(
                total_queries=0,
                anchor_accuracy=0.0,
                mean_anchor_confidence=0.0,
                mean_recall_at_5=0.0,
                mean_precision_at_1=0.0,
                median_latency_ms=0.0,
                p95_latency_ms=0.0,
                results=[],
            )

        anchor_correct_count = sum(1 for r in results if r.anchor_correct)
        latencies = [r.latency_ms for r in results]

        return EvalReport(
            total_queries=len(results),
            anchor_accuracy=anchor_correct_count / len(results),
            mean_anchor_confidence=statistics.mean(
                r.anchor_confidence for r in results
            ),
            mean_recall_at_5=statistics.mean(r.recall_at_5 for r in results),
            mean_precision_at_1=statistics.mean(r.precision_at_1 for r in results),
            median_latency_ms=statistics.median(latencies),
            p95_latency_ms=statistics.quantiles(latencies, n=20)[18]
            if len(latencies) > 1
            else latencies[0],
            results=results,
        )
