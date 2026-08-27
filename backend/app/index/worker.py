"""Dedicated enrichment worker entrypoint (docker index-worker service)."""

from __future__ import annotations

import asyncio
from pathlib import Path

from app.config import settings
from app.core.logging import configure_logging, get_logger
from app.db.session import close_db, init_db
from app.index.enrichment_queue import (
    ENRICH_CHUNK_CONTEXT_QUEUE,
    ENRICH_CHUNK_QUEUE,
    ENRICH_GRAPH_QUEUE,
    ENRICH_QUEUE,
    ENRICH_SUMMARY_QUEUE,
    ENRICH_SYMBOL_QUEUE,
    enrichment_worker_loop,
)
from app.infrastructure.qdrant_client import close_vector_store, init_vector_store
from app.infrastructure.redis_client import close_redis, init_redis
from app.intelligence.dependencies import init_intelligence_store

logger = get_logger(__name__)


def _queues_for_worker(worker_index: int, concurrency: int) -> list[str]:
    legacy = settings.enrichment_legacy_sequential_enabled
    drain_queue = [ENRICH_QUEUE] if legacy else []
    if concurrency <= 1:
        return [
            ENRICH_CHUNK_CONTEXT_QUEUE,
            ENRICH_SYMBOL_QUEUE,
            ENRICH_CHUNK_QUEUE,
            ENRICH_SUMMARY_QUEUE,
            ENRICH_GRAPH_QUEUE,
            *drain_queue,
        ]
    if concurrency == 2:
        return (
            [ENRICH_CHUNK_CONTEXT_QUEUE, ENRICH_SUMMARY_QUEUE, *drain_queue]
            if worker_index == 0
            else [ENRICH_CHUNK_QUEUE, ENRICH_SYMBOL_QUEUE, ENRICH_GRAPH_QUEUE]
        )
    if concurrency == 3:
        groups = [
            [ENRICH_CHUNK_CONTEXT_QUEUE, *drain_queue],
            [ENRICH_CHUNK_QUEUE],
            [ENRICH_SUMMARY_QUEUE, ENRICH_SYMBOL_QUEUE, ENRICH_GRAPH_QUEUE],
        ]
        return groups[worker_index]
    groups = [
        [ENRICH_CHUNK_CONTEXT_QUEUE, ENRICH_SUMMARY_QUEUE, *drain_queue],
        [ENRICH_CHUNK_QUEUE],
        [ENRICH_SYMBOL_QUEUE],
        [ENRICH_GRAPH_QUEUE],
    ]
    return groups[worker_index % len(groups)]


async def _run() -> None:
    configure_logging()
    await init_redis()
    await init_db()
    init_intelligence_store(Path(settings.intelligence_db_path))
    init_vector_store()
    concurrency = max(1, settings.enrich_worker_concurrency)
    logger.info("index.worker.started", concurrency=concurrency)
    try:
        async with asyncio.TaskGroup() as group:
            for worker_index in range(concurrency):
                group.create_task(
                    enrichment_worker_loop(
                        run_recovery=worker_index == 0,
                        queues=_queues_for_worker(worker_index, concurrency),
                    ),
                    name=f"enrichment-worker-{worker_index}",
                )
    finally:
        close_vector_store()
        await close_redis()
        await close_db()


def main() -> None:
    asyncio.run(_run())


if __name__ == "__main__":
    main()
