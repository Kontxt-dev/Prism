#!/usr/bin/env python3
"""CLI script to run evaluation harness."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

# Add backend to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.orm import sessionmaker

from app.config import settings
from app.context.assembler import ContextAssembler
from app.evaluation.runner import EvalRunner
from app.evaluation.schemas import EvalQuery
from app.intelligence.services import QueryService
from app.services.chat_memory_service import ChatMemoryService
from app.work.recall.service import WorkRecallService


async def load_queries(path: Path) -> list[EvalQuery]:
    """Load evaluation queries from JSONL file."""
    queries = []
    with open(path) as f:
        for line in f:
            if line.strip():
                data = json.loads(line)
                queries.append(EvalQuery(**data))
    return queries


async def main():
    parser = argparse.ArgumentParser(description="Run Prism evaluation harness")
    parser.add_argument(
        "--queries",
        type=Path,
        required=True,
        help="Path to JSONL file with eval queries",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("eval_results.json"),
        help="Path to write results JSON",
    )
    args = parser.parse_args()

    print(f"Loading queries from {args.queries}...")
    queries = await load_queries(args.queries)
    print(f"Loaded {len(queries)} queries")

    # Setup database session
    engine = create_async_engine(settings.database_url, echo=False)
    async_session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async with async_session() as session:
        # Setup services
        query_service = QueryService()
        memory_service = ChatMemoryService(session)
        
        def work_recall_factory(db_session):
            return WorkRecallService(db_session)

        assembler = ContextAssembler(
            query_service=query_service,
            memory_service=memory_service,
            work_recall_factory=work_recall_factory,
        )

        # Run evaluation
        runner = EvalRunner(
            session=session,
            assembler=assembler,
            work_recall_factory=work_recall_factory,
        )

        print("Running evaluation...")
        report = await runner.run_eval_set(queries)

        # Write results
        with open(args.output, "w") as f:
            json.dump(report.model_dump(), f, indent=2)

        print(f"\nResults written to {args.output}")
        print(f"\n{'='*60}")
        print(f"EVALUATION REPORT")
        print(f"{'='*60}")
        print(f"Total queries: {report.total_queries}")
        print(f"Anchor accuracy: {report.anchor_accuracy:.2%}")
        print(f"Mean anchor confidence: {report.mean_anchor_confidence:.2f}")
        print(f"Mean recall@5: {report.mean_recall_at_5:.2%}")
        print(f"Mean precision@1: {report.mean_precision_at_1:.2%}")
        print(f"Median latency: {report.median_latency_ms:.0f}ms")
        print(f"P95 latency: {report.p95_latency_ms:.0f}ms")
        print(f"{'='*60}")


if __name__ == "__main__":
    asyncio.run(main())
