"""Index worker queue assignment for enrichment parallelism."""

from __future__ import annotations

from app.index.enrichment_queue import (
    ENRICH_CHUNK_CONTEXT_QUEUE,
    ENRICH_CHUNK_QUEUE,
    ENRICH_GRAPH_QUEUE,
    ENRICH_SUMMARY_QUEUE,
    ENRICH_SYMBOL_QUEUE,
)
from app.index.worker import _context_worker_slots, _queues_for_worker


def test_context_worker_slots_default_ratio():
    assert _context_worker_slots(12) == 8
    assert _context_worker_slots(4) >= 1


def test_majority_of_workers_poll_context_queue_at_concurrency_12():
    concurrency = 12
    context_only = 0
    for idx in range(concurrency):
        queues = _queues_for_worker(idx, concurrency)
        if queues == [ENRICH_CHUNK_CONTEXT_QUEUE]:
            context_only += 1
    assert context_only >= 8


def test_tail_workers_cover_embed_and_graph_queues():
    concurrency = 12
    seen: set[str] = set()
    for idx in range(concurrency):
        for queue in _queues_for_worker(idx, concurrency):
            seen.add(queue)
    assert ENRICH_CHUNK_CONTEXT_QUEUE in seen
    assert ENRICH_CHUNK_QUEUE in seen
    assert ENRICH_SYMBOL_QUEUE in seen
    assert ENRICH_SUMMARY_QUEUE in seen
    assert ENRICH_GRAPH_QUEUE in seen


def test_low_concurrency_still_polls_all_tail_queues():
    concurrency = 4
    seen: set[str] = set()
    for idx in range(concurrency):
        for queue in _queues_for_worker(idx, concurrency):
            seen.add(queue)
    for required in (
        ENRICH_CHUNK_QUEUE,
        ENRICH_SYMBOL_QUEUE,
        ENRICH_SUMMARY_QUEUE,
        ENRICH_GRAPH_QUEUE,
    ):
        assert required in seen
