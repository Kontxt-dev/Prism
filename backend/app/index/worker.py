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
from app.observability.usage_recorder import start_usage_recorder, stop_usage_recorder

logger = get_logger(__name__)


def _context_worker_slots(concurrency: int) -> int:
    explicit = getattr(settings, "enrich_context_worker_slots", None)
    if explicit is not None and int(explicit) > 0:
        return max(1, min(concurrency, int(explicit)))
    ratio = float(getattr(settings, "enrich_context_worker_ratio", 0.67) or 0.67)
    return max(1, round(concurrency * ratio))


def _tail_queue_groups(tail_workers: int) -> list[list[str]]:
    all_q = [
        ENRICH_CHUNK_QUEUE,
        ENRICH_SYMBOL_QUEUE,
        ENRICH_SUMMARY_QUEUE,
        ENRICH_GRAPH_QUEUE,
    ]
    if tail_workers <= 1:
        return [all_q]
    if tail_workers >= len(all_q):
        return [[q] for q in all_q]
    if tail_workers == 2:
        return [[all_q[0], all_q[1]], [all_q[2], all_q[3]]]
    if tail_workers == 3:
        return [[all_q[0]], [all_q[1], all_q[2]], [all_q[3]]]
    return [all_q]


def _queues_for_worker(worker_index: int, concurrency: int) -> list[str]:
    legacy = settings.enrichment_legacy_sequential_enabled
    drain_queue = [ENRICH_QUEUE] if legacy else []
    context_slots = _context_worker_slots(concurrency)
    if worker_index < context_slots:
        queues = [ENRICH_CHUNK_CONTEXT_QUEUE]
        if worker_index == 0 and drain_queue:
            queues = [*drain_queue, *queues]
        return queues

    tail_index = worker_index - context_slots
    tail_workers = max(1, concurrency - context_slots)
    groups = _tail_queue_groups(tail_workers)
    return groups[tail_index % len(groups)]


async def _run() -> None:
    configure_logging()
    await init_redis()
    await init_db()
    init_intelligence_store(Path(settings.intelligence_db_path))
    start_usage_recorder()
    init_vector_store()
    concurrency = max(1, settings.enrich_worker_concurrency)
    logger.info(
        "index.worker.started",
        concurrency=concurrency,
        context_slots=_context_worker_slots(concurrency),
    )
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
        await stop_usage_recorder()
        close_vector_store()
        await close_redis()
        await close_db()


def main() -> None:
    asyncio.run(_run())


if __name__ == "__main__":
    main()
