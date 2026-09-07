from __future__ import annotations

import asyncio
import json
import time
import uuid as uuid_lib
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import select

from app.config import settings
from app.core.enums import IndexStatus
from app.core.logging import get_logger
from app.db.models.project import Project
from app.db.session import async_session_factory
from app.infrastructure.redis_client import get_redis
from app.intelligence.dependencies import get_intelligence_repository
from app.intelligence.embedder import build_embed_text
from app.intelligence.hashing import sha256_text
from app.intelligence.services import IngestService
from app.observability.usage_context import BILLING_ACTOR_SYSTEM, usage_scope
from app.repositories.project_repository import ProjectRepository

logger = get_logger(__name__)

ENRICH_QUEUE = "index:enrich:queue"
ENRICH_DLQ = "index:enrich:dlq"
ENRICH_DEDUP_PREFIX = "index:enrich:dedup"
ENRICH_LOCK_PREFIX = "index:enrich:lock"
ENRICH_SYMBOL_QUEUE = "index:enrich:symbols"
ENRICH_CHUNK_QUEUE = "index:enrich:chunks"
ENRICH_SUMMARY_QUEUE = "index:enrich:summaries"
ENRICH_GRAPH_QUEUE = "index:enrich:graph"
ENRICH_PENDING_PREFIX = "index:enrich:pending"
ENRICH_GROUP_PREFIX = "index:enrich:group"
ENRICH_CHUNK_CONTEXT_QUEUE = "index:enrich:chunk_contexts"
ENRICH_CONSUMER_PREFIX = "index:enrich:consumer"

_FILE_CONTENT_CACHE: Any = None


def _get_file_content_cache() -> Any:
    global _FILE_CONTENT_CACHE
    if _FILE_CONTENT_CACHE is None:
        from app.intelligence.contextual_chunk import FileContentCache

        _FILE_CONTENT_CACHE = FileContentCache()
    return _FILE_CONTENT_CACHE
MAX_RETRIES = 3
RETRY_DELAYS_SEC = (5, 30, 120)
RECOVER_IDLE_MS = 60_000

VALID_STEPS = frozenset({"summaries", "chunk_contexts", "embeddings", "chunk_embeddings", "graph", "finalize"})

ProgressCallback = Callable[..., Awaitable[None]]


class EnrichmentCancelled(Exception):
    pass


def _symbols_needing_summary(symbols: list[dict[str, Any]]) -> int:
    return sum(
        1
        for sym in symbols
        if not sym.get("summary")
        and not sym.get("docstring")
        and len(sym.get("signature") or "") >= 80
    )


def _compute_enrichment_total(
    *,
    need_summary: int,
    symbol_count: int,
    chunk_count: int,
) -> int:
    """Absolute work units: each summarized/embedded item + 1 for graph."""
    return max(need_summary + symbol_count + chunk_count + 1, 1)


def _compute_enrichment_total_v2(
    *,
    need_summary: int,
    symbol_count: int,
    chunk_count: int,
    context_files: int,
) -> int:
    """Work units including per-file contextual enrichment when enabled."""
    return max(need_summary + symbol_count + chunk_count + context_files + 1, 1)


def _dedup_key(project_id: UUID, index_generation: int) -> str:
    return f"{ENRICH_DEDUP_PREFIX}:{project_id}:{index_generation}"


def _lock_key(project_id: UUID) -> str:
    return f"{ENRICH_LOCK_PREFIX}:{project_id}"


def _file_lock_key(project_id: UUID, file_path: str) -> str:
    return f"{ENRICH_LOCK_PREFIX}:file:{project_id}:{sha256_text(file_path)}"


def _consumer_name() -> str:
    import os
    import socket

    return f"{ENRICH_CONSUMER_PREFIX}:{socket.gethostname()}:{os.getpid()}"


def _group_name(queue: str) -> str:
    return f"{ENRICH_GROUP_PREFIX}:{queue}"


async def _ensure_group(queue: str) -> None:
    redis = get_redis()
    group = _group_name(queue)
    try:
        await redis.xgroup_create(queue, group, id="0-0", mkstream=True)
    except Exception as exc:
        if "BUSYGROUP" not in str(exc):
            raise


def _normalize_redis_value(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, bytes):
        return value.decode()
    return str(value)


async def _read_stream(queue: str) -> tuple[str, dict[str, Any]] | None:
    redis = get_redis()
    await _ensure_group(queue)
    group = _group_name(queue)
    consumer = _consumer_name()
    item = await redis.xreadgroup(
        group,
        consumer,
        streams={queue: ">"},
        count=1,
        block=1000,
    )
    if not item:
        return None
    _, entries = item[0]
    message_id, fields = entries[0]
    payload_raw = _normalize_redis_value(fields.get("payload"))
    if not payload_raw:
        await redis.xack(queue, group, message_id)
        return None
    return message_id, json.loads(payload_raw)


def _normalize_resume_step(stage: str | None) -> str:
    if stage in VALID_STEPS:
        return stage
    if stage in {"queued", "done", "failed", "cancelled", None}:
        return "summaries"
    # Legacy: after symbols were stored as stage=embeddings mid-flight.
    return "summaries"


async def _clear_dedup(project_id: UUID, index_generation: int) -> None:
    redis = get_redis()
    await redis.delete(_dedup_key(project_id, index_generation))


async def enqueue_enrichment(
    project_id: UUID,
    index_generation: int,
    *,
    batch_seq: int | None = None,
    step: str = "summaries",
    offset: int = 0,
    dedup: bool = True,
) -> None:
    redis = get_redis()
    if dedup:
        if not await redis.set(_dedup_key(project_id, index_generation), "1", nx=True, ex=3600):
            return
    payload = {
        "project_id": str(project_id),
        "index_generation": index_generation,
        "batch_seq": batch_seq,
        "step": step,
        "offset": offset,
        "retry_count": 0,
    }
    await _ensure_group(ENRICH_QUEUE)
    await redis.xadd(ENRICH_QUEUE, {"payload": json.dumps(payload)})
    logger.info(
        "index.enrich.enqueued",
        project_id=str(project_id),
        step=step,
        offset=offset,
        generation=index_generation,
    )


def _batch_ids(ids: list[str], *, size: int) -> list[list[str]]:
    if not ids:
        return []
    if size < 1:
        size = 1
    return [ids[i : i + size] for i in range(0, len(ids), size)]


def _pending_set_key(queue: str, project_id: UUID) -> str:
    return f"{ENRICH_PENDING_PREFIX}:{queue}:{project_id}"


async def _enqueue_entity_batches(
    *,
    queue: str,
    project_id: UUID,
    field: str,
    ids: list[str],
    batch_size: int,
) -> None:
    if not ids:
        return
    redis = get_redis()
    pending_key = _pending_set_key(queue, project_id)
    added: list[str] = []
    for entity_id in ids:
        if await redis.sadd(pending_key, entity_id):
            added.append(entity_id)
    if not added:
        return
    await redis.expire(pending_key, 86400)
    for batch in _batch_ids(added, size=batch_size):
        payload = {"project_id": str(project_id), field: batch, "retry_count": 0}
        await _ensure_group(queue)
        await redis.xadd(queue, {"payload": json.dumps(payload)})


async def enqueue_symbol_embeddings(project_id: UUID, symbol_ids: list[str]) -> None:
    await _enqueue_entity_batches(
        queue=ENRICH_SYMBOL_QUEUE,
        project_id=project_id,
        field="symbol_ids",
        ids=symbol_ids,
        batch_size=max(1, settings.enrich_embedding_chunk_size),
    )


async def enqueue_chunk_embeddings(project_id: UUID, chunk_ids: list[str]) -> None:
    await _enqueue_entity_batches(
        queue=ENRICH_CHUNK_QUEUE,
        project_id=project_id,
        field="chunk_ids",
        ids=chunk_ids,
        batch_size=max(1, settings.enrich_embedding_chunk_size),
    )


async def enqueue_chunk_context_files(
    project_id: UUID, *, file_paths: list[str] | None = None
) -> int:
    """Enqueue contextual-enrichment jobs batched by file (parallel, per-file lock)."""
    intel_repo = get_intelligence_repository()
    paths = file_paths or intel_repo.list_chunk_context_file_paths(str(project_id))
    if not paths:
        return 0
    redis = get_redis()
    pending_key = _pending_set_key(ENRICH_CHUNK_CONTEXT_QUEUE, project_id)
    added: list[str] = []
    for file_path in paths:
        if await redis.sadd(pending_key, file_path):
            added.append(file_path)
    if not added:
        return 0
    await redis.expire(pending_key, 86400)
    batch_size = max(1, int(getattr(settings, "contextual_enrichment_file_batch", 4) or 4))
    job_count = 0
    for start in range(0, len(added), batch_size):
        batch = added[start : start + batch_size]
        payload = {
            "project_id": str(project_id),
            "file_paths": batch,
            "retry_count": 0,
        }
        await _ensure_group(ENRICH_CHUNK_CONTEXT_QUEUE)
        await redis.xadd(ENRICH_CHUNK_CONTEXT_QUEUE, {"payload": json.dumps(payload)})
        job_count += 1
    logger.info(
        "index.enrich.context_files_enqueued",
        project_id=str(project_id),
        file_count=len(added),
        job_count=job_count,
        batch_size=batch_size,
    )
    return len(added)


async def enqueue_summaries(project_id: UUID, symbol_ids: list[str]) -> None:
    await _enqueue_entity_batches(
        queue=ENRICH_SUMMARY_QUEUE,
        project_id=project_id,
        field="symbol_ids",
        ids=symbol_ids,
        batch_size=max(1, settings.llm_summary_batch_size),
    )


async def enqueue_graph(
    project_id: UUID, index_generation: int, *, batch_seq: int | None = None
) -> None:
    redis = get_redis()
    pending_key = _pending_set_key(ENRICH_GRAPH_QUEUE, project_id)
    if not await redis.sadd(pending_key, "graph"):
        return
    await redis.expire(pending_key, 86400)
    payload = {
        "project_id": str(project_id),
        "index_generation": index_generation,
        "batch_seq": batch_seq,
        "retry_count": 0,
    }
    await _ensure_group(ENRICH_GRAPH_QUEUE)
    await redis.xadd(ENRICH_GRAPH_QUEUE, {"payload": json.dumps(payload)})


async def _clear_pending_project(project_id: UUID) -> None:
    redis = get_redis()
    await redis.delete(
        *[
            _pending_set_key(queue, project_id)
            for queue in (
                ENRICH_SYMBOL_QUEUE,
                ENRICH_CHUNK_QUEUE,
                ENRICH_SUMMARY_QUEUE,
                ENRICH_GRAPH_QUEUE,
                ENRICH_CHUNK_CONTEXT_QUEUE,
            )
        ]
    )


async def _release_pending_payload(queue: str, payload: dict) -> None:
    project_raw = payload.get("project_id")
    if not project_raw:
        return
    project_id = UUID(project_raw)
    redis = get_redis()
    if queue == ENRICH_SYMBOL_QUEUE:
        ids = list(payload.get("symbol_ids") or [])
    elif queue == ENRICH_CHUNK_QUEUE:
        ids = list(payload.get("chunk_ids") or [])
    elif queue == ENRICH_SUMMARY_QUEUE:
        ids = list(payload.get("symbol_ids") or [])
    elif queue == ENRICH_GRAPH_QUEUE:
        ids = ["graph"]
    elif queue == ENRICH_CHUNK_CONTEXT_QUEUE:
        paths = list(payload.get("file_paths") or [])
        if not paths:
            file_path = payload.get("file_path")
            ids = [file_path] if file_path else []
        else:
            ids = paths
    else:
        ids = []
    if ids:
        await redis.srem(_pending_set_key(queue, project_id), *ids)


async def update_enrichment_progress(
    project_id: UUID,
    *,
    stage: str | None = None,
    completed: int | None = None,
    delta: int = 0,
    total: int | None = None,
    offset: int | None = None,
) -> None:
    async with async_session_factory() as session:
        result = await session.execute(
            select(Project).where(Project.id == project_id).with_for_update()
        )
        project = result.scalar_one_or_none()
        if project is None:
            return
        if project.index_status == IndexStatus.CANCELLED.value:
            raise EnrichmentCancelled("Indexing cancelled")
        if stage is not None:
            project.enrichment_stage = stage
        if total is not None:
            project.enrichment_total = total
        if completed is not None:
            project.enrichment_completed = completed
        elif delta:
            project.enrichment_completed = max(0, (project.enrichment_completed or 0) + delta)
        if offset is not None:
            project.enrichment_offset = offset
        project.enrichment_heartbeat_at = datetime.now(UTC)
        project.semantic_lag = get_intelligence_repository().count_semantic_lag(str(project_id))
        await session.commit()


async def schedule_contextual_reenrichment(
    project_id: UUID,
    index_generation: int,
    *,
    batch_seq: int | None = None,
    force: bool = False,
) -> int:
    """Incremental contextual re-enrichment; force=true resets all chunk contexts."""
    force = force or getattr(settings, "force_contextual_reenrich", False)
    intel_repo = get_intelligence_repository()
    reset_count = 0
    if force:
        reset_count = intel_repo.reset_chunk_contexts_for_reenrich(str(project_id))
    await schedule_semantic_enrichment(
        project_id,
        index_generation,
        batch_seq=batch_seq,
        force_context=force,
    )
    pending_files = len(intel_repo.list_chunk_context_file_paths(str(project_id)))
    logger.info(
        "index.enrich.contextual_reenrich_scheduled",
        project_id=str(project_id),
        reset_count=reset_count,
        pending_context_files=pending_files,
        force=force,
    )
    return reset_count if force else pending_files


async def ensure_project_enrichment(
    project_id: UUID,
    index_generation: int,
    *,
    batch_seq: int | None = None,
) -> None:
    """Start semantic enrichment if not already running for this project."""
    async with async_session_factory() as session:
        repo = ProjectRepository(session)
        project = await repo.get_by_id(project_id)
        if project is None:
            return
        if project.index_status == IndexStatus.CANCELLED.value:
            return
        if project.index_status == IndexStatus.READY_SEMANTIC.value:
            return
    await schedule_semantic_enrichment(project_id, index_generation, batch_seq=batch_seq)


async def schedule_semantic_enrichment(
    project_id: UUID,
    index_generation: int,
    *,
    batch_seq: int | None = None,
    force_context: bool = False,
) -> None:
    """Unified semantic scheduler: context (when enabled) before gated chunk embed."""
    contextual = getattr(settings, "contextual_enrichment_enabled", True)
    intel_repo = get_intelligence_repository()
    all_symbols = intel_repo.list_active_symbols_detailed(str(project_id))
    all_chunks = intel_repo.list_active_code_chunks(str(project_id))
    symbols = [sym for sym in all_symbols if sym.get("vector_status") != "ready"]
    chunks = [chunk for chunk in all_chunks if chunk.get("vector_status") != "ready"]
    summary_symbol_ids = [
        sym["symbol_id"]
        for sym in all_symbols
        if sym.get("summary_status") == "pending"
    ]
    need_summary = len(summary_symbol_ids)
    context_files = (
        len(intel_repo.list_chunk_context_file_paths(str(project_id)))
        if contextual
        else 0
    )
    enrichment_total = (
        _compute_enrichment_total_v2(
            need_summary=need_summary,
            symbol_count=len(symbols),
            chunk_count=len(chunks),
            context_files=context_files,
        )
        if contextual
        else _compute_enrichment_total(
            need_summary=need_summary,
            symbol_count=len(symbols),
            chunk_count=len(chunks),
        )
    )
    semantic_lag = intel_repo.count_semantic_lag(str(project_id))
    initial_stage = (
        "chunk_contexts"
        if contextual and context_files > 0
        else ("summaries" if need_summary > 0 else "embeddings")
    )
    already_running = False

    async with async_session_factory() as session:
        repo = ProjectRepository(session)
        project = await repo.get_by_id(project_id)
        if project is None:
            return
        if project.index_status == IndexStatus.CANCELLED.value:
            return
        already_running = (
            project.index_status == IndexStatus.INDEXING_SEMANTIC.value
            and (project.enrichment_total or 0) > 0
        )
        if already_running and not force_context:
            project.enrichment_total = max(
                project.enrichment_total or 0,
                (project.enrichment_completed or 0) + enrichment_total,
            )
        else:
            project.enrichment_total = enrichment_total
            if not already_running:
                project.enrichment_completed = 0
                project.enrichment_offset = 0
            project.enrichment_stage = initial_stage
        project.enrichment_heartbeat_at = datetime.now(UTC)
        project.index_status = IndexStatus.INDEXING_SEMANTIC.value
        project.index_error = None
        project.semantic_lag = semantic_lag
        await session.commit()

    if not already_running or force_context:
        await _clear_pending_project(project_id)
    logger.info(
        "index.enrich.scheduled",
        project_id=str(project_id),
        need_summary=need_summary,
        symbol_count=len(symbols),
        chunk_count=len(chunks),
        context_files=context_files,
        contextual=contextual,
        enrichment_total=enrichment_total,
    )
    await enqueue_summaries(project_id, summary_symbol_ids)
    await enqueue_symbol_embeddings(project_id, [s["symbol_id"] for s in symbols])
    if contextual:
        await enqueue_chunk_context_files(project_id)
        embed_ready_chunks = [
            c["chunk_id"]
            for c in all_chunks
            if c.get("context_status") in ("ready", "skipped")
            and c.get("vector_status") != "ready"
        ]
        if embed_ready_chunks:
            await enqueue_chunk_embeddings(project_id, embed_ready_chunks)
    else:
        # Contextual enrichment is off: nothing will ever move these chunks out of
        # 'pending' context_status, which would otherwise permanently inflate
        # count_semantic_lag() and block _finalize_enrichment() forever.
        stale_context_ids = [
            c["chunk_id"]
            for c in all_chunks
            if (c.get("context_status") or "pending") in ("pending", "failed")
        ]
        if stale_context_ids:
            intel_repo.mark_chunk_context_skipped(str(project_id), stale_context_ids)
        await enqueue_chunk_embeddings(project_id, [c["chunk_id"] for c in chunks])
    await enqueue_graph(project_id, index_generation, batch_seq=batch_seq)


async def schedule_project_enrichment(
    project_id: UUID,
    index_generation: int,
    *,
    batch_seq: int | None = None,
) -> None:
    """Backward-compatible alias for schedule_semantic_enrichment."""
    await schedule_semantic_enrichment(
        project_id, index_generation, batch_seq=batch_seq
    )


async def _mark_enrichment_failed(project_id: UUID, error: str, index_generation: int) -> None:
    async with async_session_factory() as session:
        repo = ProjectRepository(session)
        project = await repo.get_by_id(project_id)
        if project is None:
            return
        project.index_status = IndexStatus.FAILED.value
        project.index_error = f"Semantic enrichment failed: {error}"[:4096]
        project.enrichment_stage = "failed"
        project.enrichment_heartbeat_at = datetime.now(UTC)
        await session.commit()
    await _clear_dedup(project_id, index_generation)


async def _mark_enrichment_cancelled(project_id: UUID, index_generation: int) -> None:
    await _clear_dedup(project_id, index_generation)
    async with async_session_factory() as session:
        repo = ProjectRepository(session)
        project = await repo.get_by_id(project_id)
        if project is None:
            return
        project.enrichment_stage = "cancelled"
        project.enrichment_heartbeat_at = datetime.now(UTC)
        await session.commit()


async def _acquire_lock(project_id: UUID) -> str | None:
    redis = get_redis()
    token = str(uuid_lib.uuid4())
    ok = await redis.set(_lock_key(project_id), token, nx=True, ex=settings.enrich_lock_ttl_sec)
    return token if ok else None


async def _refresh_lock(project_id: UUID, token: str) -> None:
    redis = get_redis()
    current = _normalize_redis_value(await redis.get(_lock_key(project_id)))
    if current == token:
        await redis.expire(_lock_key(project_id), settings.enrich_lock_ttl_sec)


async def _release_lock(project_id: UUID, token: str) -> None:
    redis = get_redis()
    current = _normalize_redis_value(await redis.get(_lock_key(project_id)))
    if current == token:
        await redis.delete(_lock_key(project_id))


async def _acquire_file_lock(project_id: UUID, file_path: str) -> str | None:
    redis = get_redis()
    token = str(uuid_lib.uuid4())
    ok = await redis.set(
        _file_lock_key(project_id, file_path),
        token,
        nx=True,
        ex=settings.enrich_lock_ttl_sec,
    )
    return token if ok else None


async def _release_file_lock(project_id: UUID, file_path: str, token: str) -> None:
    redis = get_redis()
    key = _file_lock_key(project_id, file_path)
    current = _normalize_redis_value(await redis.get(key))
    if current == token:
        await redis.delete(key)


async def _run_summaries_step(
    *,
    ingest: IngestService,
    project_id: UUID,
    offset: int,
    progress: ProgressCallback,
) -> tuple[int, bool]:
    """Process one LLM summary chunk. Returns (next_offset, has_more)."""
    if offset <= 0:
        await progress(stage="summaries", offset=0)
    next_offset, has_more = await ingest.summarize_symbols_chunk(
        project_id=project_id,
        offset=offset,
        progress=progress,
    )
    await progress(stage="summaries", offset=next_offset)
    return next_offset, has_more


async def _sync_progress_denominator(
    project_id: UUID,
    *,
    stage: str,
    offset: int,
) -> None:
    """Raise enrichment_total so completed+remaining never overflows the bar."""
    intel = get_intelligence_repository()
    symbol_count = len(intel.list_active_symbols_detailed(str(project_id)))
    chunk_count = len(intel.list_active_code_chunks(str(project_id)))
    if stage == "embeddings":
        remaining = max(0, symbol_count - max(0, offset)) + chunk_count + 1
    elif stage == "chunk_embeddings":
        remaining = max(0, chunk_count - max(0, offset)) + 1
    elif stage == "graph":
        remaining = 1
    else:
        return

    async with async_session_factory() as session:
        repo = ProjectRepository(session)
        project = await repo.get_by_id(project_id)
        if project is None:
            return
        completed = project.enrichment_completed or 0
        desired = completed + remaining
        if (project.enrichment_total or 0) < desired:
            project.enrichment_total = desired
            project.enrichment_heartbeat_at = datetime.now(UTC)
            await session.commit()
            logger.info(
                "index.enrich.total_synced",
                project_id=str(project_id),
                stage=stage,
                enrichment_total=desired,
                completed=completed,
                remaining=remaining,
            )


async def _project_root_path(project_id: UUID) -> str | None:
    async with async_session_factory() as session:
        repo = ProjectRepository(session)
        project = await repo.get_by_id(project_id)
        if project is None:
            return None
        if getattr(project, "is_overlay", False):
            # Overlay content lives in SQLite from the agent batch. The overlay
            # row's root_path may point at the parent GitHub clone, which would
            # enrich committed files instead of local WIP.
            return None
        return str(project.host_root_path or project.root_path or "") or None


async def _run_chunk_contexts_step(
    *,
    ingest: IngestService,
    project_id: UUID,
    offset: int,
    progress: ProgressCallback,
) -> tuple[int, bool]:
    """Generate LLM chunk contexts for one batch of files."""
    from app.config import settings

    if not getattr(settings, "contextual_enrichment_enabled", True):
        await progress(stage="chunk_contexts", offset=0)
        return 0, False

    intel = get_intelligence_repository()
    files = intel.list_chunk_context_file_paths(str(project_id))
    batch_size = max(1, int(getattr(settings, "contextual_enrichment_file_batch", 4) or 4))
    total = len(files)
    if total == 0:
        await progress(stage="chunk_contexts", offset=0)
        return 0, False

    start = max(0, offset)
    if start >= total:
        await progress(stage="chunk_contexts", offset=total)
        return total, False

    batch = files[start : start + batch_size]
    root_path = await _project_root_path(project_id)
    await progress(stage="chunk_contexts", offset=start)
    updated = await ingest.apply_chunk_contexts_batch(
        project_id=project_id,
        file_paths=batch,
        root_path=root_path,
        file_cache=_get_file_content_cache(),
    )
    next_offset = start + len(batch)
    await progress(stage="chunk_contexts", delta=len(batch), offset=next_offset)
    return next_offset, next_offset < total


async def _run_embeddings_step(
    *,
    ingest: IngestService,
    project_id: UUID,
    offset: int,
    progress: ProgressCallback,
) -> tuple[int, bool]:
    """Embed one symbol batch. Returns (next_offset, has_more)."""
    await _sync_progress_denominator(project_id, stage="embeddings", offset=offset)
    symbols = get_intelligence_repository().list_active_symbols_detailed(str(project_id))
    chunk_size = max(1, settings.enrich_embedding_chunk_size)
    total = len(symbols)
    if total == 0:
        await progress(stage="embeddings", offset=0)
        return 0, False

    start = max(0, offset)
    if start >= total:
        await progress(stage="embeddings", offset=total)
        return total, False

    batch = symbols[start : start + chunk_size]
    logger.info(
        "index.enrich.embeddings_batch",
        project_id=str(project_id),
        offset=start,
        batch_size=len(batch),
        total=total,
    )
    await progress(stage="embeddings", offset=start)
    await ingest.apply_embeddings_chunk(project_id=project_id, symbols=batch)
    next_offset = start + len(batch)
    await progress(stage="embeddings", delta=len(batch), offset=next_offset)
    return next_offset, next_offset < total


async def _run_chunk_embeddings_step(
    *,
    ingest: IngestService,
    project_id: UUID,
    offset: int,
    progress: ProgressCallback,
) -> tuple[int, bool]:
    """Embed one AST code-chunk batch. Returns (next_offset, has_more)."""
    await _sync_progress_denominator(project_id, stage="chunk_embeddings", offset=offset)
    next_offset, has_more = await ingest.apply_code_chunk_embeddings(
        project_id=project_id,
        offset=offset,
        limit=settings.enrich_embedding_chunk_size,
    )
    if offset <= 0 and next_offset == 0 and not has_more:
        await progress(stage="chunk_embeddings", offset=0)
        return 0, False
    delta = max(0, next_offset - max(0, offset))
    logger.info(
        "index.enrich.chunk_embeddings_batch",
        project_id=str(project_id),
        offset=offset,
        next_offset=next_offset,
        has_more=has_more,
    )
    await progress(stage="chunk_embeddings", delta=delta, offset=next_offset)
    return next_offset, has_more


async def _run_graph_step(
    *,
    ingest: IngestService,
    project_id: UUID,
    batch_seq: int | None,
    progress: ProgressCallback,
) -> None:
    await _sync_progress_denominator(project_id, stage="graph", offset=0)
    await progress(stage="graph", offset=0)
    try:
        # run_graph_analysis is synchronous networkx work; run it off the event
        # loop with a hard timeout so a slow/hung graph can never wedge this
        # project (and the shared worker's single graph-queue consumer) forever.
        await asyncio.wait_for(
            asyncio.to_thread(ingest.run_graph_analysis, project_id, batch_seq=batch_seq),
            timeout=120,
        )
    except Exception as exc:
        logger.warning(
            "index.enrich.graph_step_failed",
            project_id=str(project_id),
            error=str(exc),
        )
    await progress(stage="graph", delta=1, offset=0)

    from app.work.code_relink import trigger_work_relink_background

    trigger_work_relink_background(project_id)


async def _finalize_enrichment(
    project_id: UUID, *, expected_generation: int | None = None
) -> bool:
    async with async_session_factory() as session:
        result = await session.execute(
            select(Project).where(Project.id == project_id).with_for_update()
        )
        project = result.scalar_one_or_none()
        if project is None:
            return False
        if expected_generation is not None and project.index_generation != expected_generation:
            return False
        from app.intelligence.services import IngestService

        ingest = IngestService(get_intelligence_repository())
        missing_vectors = ingest.reconcile_vector_integrity(project_id)
        if missing_vectors:
            logger.warning(
                "index.enrich.vector_reconcile_pending",
                project_id=str(project_id),
                missing_vectors=missing_vectors,
            )
            return False
        from app.intelligence.integrity_reconciler import reconcile_index_integrity

        integrity = reconcile_index_integrity(get_intelligence_repository(), str(project_id))
        if not integrity.get("ok"):
            logger.error(
                "index.enrich.integrity_blocked_ready",
                project_id=str(project_id),
                issues=integrity.get("issues"),
            )
            project.index_error = (
                "Semantic readiness blocked: index integrity check failed: "
                + str(integrity.get("issues") or [])[:3500]
            )
            project.enrichment_heartbeat_at = datetime.now(UTC)
            await session.commit()
            return False
        # Fail closed on batch ledger gaps / truncated scans recorded on the project.
        scan_meta = getattr(project, "stack_json", None) or {}
        if isinstance(scan_meta, dict) and scan_meta.get("index_truncated"):
            logger.error(
                "index.enrich.truncated_scan_blocked_ready",
                project_id=str(project_id),
                scan_meta=scan_meta.get("scan_counts"),
            )
            project.index_error = "Semantic readiness blocked: index scan was truncated"
            await session.commit()
            return False
        if get_intelligence_repository().count_semantic_lag(str(project_id)) > 0:
            return False
        # Optional Zoekt revision gate — stale exact-search must not claim ready.
        try:
            from app.infrastructure.zoekt_client import zoekt_healthcheck

            if settings.zoekt_enabled and not await zoekt_healthcheck():
                logger.error(
                    "index.enrich.zoekt_unhealthy_blocked_ready",
                    project_id=str(project_id),
                )
                project.index_error = "Semantic readiness blocked: Zoekt unhealthy"
                await session.commit()
                return False
        except Exception as exc:
            logger.warning(
                "index.enrich.zoekt_gate_check_failed",
                project_id=str(project_id),
                error=str(exc),
            )
        project.index_status = IndexStatus.READY_SEMANTIC.value
        project.enrichment_completed = project.enrichment_total
        project.enrichment_stage = "done"
        project.enrichment_offset = 0
        project.last_synced_at = datetime.now(UTC)
        project.enrichment_heartbeat_at = datetime.now(UTC)
        project.index_error = None
        project.semantic_lag = 0
        snapshot_generation = int(project.index_generation or 0)
        snapshot_commit = getattr(project, "remote_head_sha", None)
        snapshot_scan_meta = scan_meta if isinstance(scan_meta, dict) else {}
        snapshot_integrity_ok = bool(integrity.get("ok"))
        snapshot_vector_parity_ok = not missing_vectors
        await session.commit()
    try:
        from app.intelligence.idf_stats import refresh_project_idf

        refresh_project_idf(get_intelligence_repository(), str(project_id))
    except Exception as exc:
        logger.warning("index.enrich.idf_refresh_failed", project_id=str(project_id), error=str(exc))
    try:
        from app.index.snapshot import SnapshotState, get_snapshot_publisher

        pub = get_snapshot_publisher()
        snap = pub.start_snapshot(
            repository_id=project_id,
            index_generation=snapshot_generation,
            policy_hash=str(snapshot_scan_meta.get("policy_hash") or "default"),
            commit_sha=snapshot_commit,
        )
        pub.transition(snap, SnapshotState.STRUCTURAL_BUILDING)
        pub.transition(snap, SnapshotState.STRUCTURAL_READY)
        pub.transition(snap, SnapshotState.SEMANTIC_BUILDING)
        if snap.state != SnapshotState.CANDIDATE_READY:
            pub.transition(snap, SnapshotState.CANDIDATE_READY)
        counts = snapshot_scan_meta.get("scan_counts") or {}
        pub.set_scan_stats(
            snap,
            truncated=bool(snapshot_scan_meta.get("index_truncated")),
            counts=counts if isinstance(counts, dict) else {},
        )
        pub.set_integrity(
            snap,
            integrity_ok=snapshot_integrity_ok,
            vector_parity_ok=snapshot_vector_parity_ok,
        )
        pub.publish(snap)
    except Exception as exc:
        logger.warning(
            "index.enrich.snapshot_publish_failed",
            project_id=str(project_id),
            error=str(exc),
        )
    logger.info("index.enrich.done", project_id=str(project_id))
    return True


async def _process_enrichment_job(payload: dict) -> None:
    project_id = UUID(payload["project_id"])
    index_generation = int(payload.get("index_generation", 0))
    batch_seq = payload.get("batch_seq")
    step = payload.get("step") or "summaries"
    offset = int(payload.get("offset") or 0)
    if batch_seq is not None:
        batch_seq = int(batch_seq)

    async with async_session_factory() as session:
        repo = ProjectRepository(session)
        project = await repo.get_by_id(project_id)
        if project is None:
            return
        if index_generation and project.index_generation > index_generation:
            logger.info(
                "index.enrich.stale_job",
                project_id=str(project_id),
                job_generation=index_generation,
                project_generation=project.index_generation,
            )
            return
        if project.index_status == IndexStatus.CANCELLED.value:
            logger.info("index.enrich.cancelled", project_id=str(project_id))
            await _mark_enrichment_cancelled(project_id, index_generation)
            return
        if project.index_status == IndexStatus.READY_SEMANTIC.value:
            await _clear_dedup(project_id, index_generation)
            return

    lock_token = await _acquire_lock(project_id)
    if lock_token is None:
        await asyncio.sleep(2)
        await enqueue_enrichment(
            project_id,
            index_generation,
            batch_seq=batch_seq,
            step=step,
            offset=offset,
            dedup=False,
        )
        return

    try:
        async with async_session_factory() as session:
            repo = ProjectRepository(session)
            project = await repo.get_by_id(project_id)
            if project is None:
                return
            if step == "summaries" and offset <= 0:
                ingest = IngestService(get_intelligence_repository())
                ingest.finalize_structural(project_id)
                project.index_status = IndexStatus.READY_STRUCTURAL.value
                project.last_synced_at = datetime.now(UTC)
                project.enrichment_heartbeat_at = datetime.now(UTC)
                await session.commit()
                try:
                    from app.index.snapshot import SnapshotState, get_snapshot_publisher

                    pub = get_snapshot_publisher()
                    scan_meta = project.stack_json if isinstance(project.stack_json, dict) else {}
                    snap = pub.start_snapshot(
                        repository_id=project_id,
                        index_generation=int(project.index_generation or 0),
                        policy_hash=str(scan_meta.get("policy_hash") or "default"),
                        commit_sha=getattr(project, "remote_head_sha", None),
                    )
                    pub.transition(snap, SnapshotState.STRUCTURAL_BUILDING)
                    pub.transition(snap, SnapshotState.STRUCTURAL_READY)
                    counts = scan_meta.get("scan_counts") or {}
                    pub.set_scan_stats(
                        snap,
                        truncated=bool(scan_meta.get("index_truncated")),
                        counts=counts if isinstance(counts, dict) else {},
                    )
                    pub.set_integrity(snap, integrity_ok=True, vector_parity_ok=False)
                    pub.publish(snap, structural_only=True)
                except Exception as exc:
                    logger.warning(
                        "index.enrich.snapshot_structural_publish_failed",
                        project_id=str(project_id),
                        error=str(exc),
                    )

            project.index_status = IndexStatus.INDEXING_SEMANTIC.value
            if not project.enrichment_stage or project.enrichment_stage == "queued":
                project.enrichment_stage = step
            await session.commit()

        async def progress(
            *,
            stage: str | None = None,
            completed: int | None = None,
            delta: int = 0,
            offset: int | None = None,
        ) -> None:
            await update_enrichment_progress(
                project_id,
                stage=stage,
                completed=completed,
                delta=delta,
                offset=offset,
            )
            await _refresh_lock(project_id, lock_token)

        ingest = IngestService(get_intelligence_repository())

        if step == "summaries":
            next_offset, has_more = await _run_summaries_step(
                ingest=ingest,
                project_id=project_id,
                offset=offset,
                progress=progress,
            )
            if has_more:
                await enqueue_enrichment(
                    project_id,
                    index_generation,
                    batch_seq=batch_seq,
                    step="summaries",
                    offset=next_offset,
                    dedup=False,
                )
            else:
                from app.config import settings as enrich_settings

                next_step = (
                    "chunk_contexts"
                    if getattr(enrich_settings, "contextual_enrichment_enabled", True)
                    else "embeddings"
                )
                await enqueue_enrichment(
                    project_id,
                    index_generation,
                    batch_seq=batch_seq,
                    step=next_step,
                    offset=0,
                    dedup=False,
                )
            return

        if step == "chunk_contexts":
            if not settings.enrichment_legacy_sequential_enabled:
                logger.info(
                    "index.enrich.legacy_chunk_contexts_skipped",
                    project_id=str(project_id),
                )
                await enqueue_enrichment(
                    project_id,
                    index_generation,
                    batch_seq=batch_seq,
                    step="embeddings",
                    offset=0,
                    dedup=False,
                )
                return
            next_offset, has_more = await _run_chunk_contexts_step(
                ingest=ingest,
                project_id=project_id,
                offset=offset,
                progress=progress,
            )
            if has_more:
                await enqueue_enrichment(
                    project_id,
                    index_generation,
                    batch_seq=batch_seq,
                    step="chunk_contexts",
                    offset=next_offset,
                    dedup=False,
                )
            else:
                await enqueue_enrichment(
                    project_id,
                    index_generation,
                    batch_seq=batch_seq,
                    step="embeddings",
                    offset=0,
                    dedup=False,
                )
            return

        if step == "embeddings":
            next_offset, has_more = await _run_embeddings_step(
                ingest=ingest,
                project_id=project_id,
                offset=offset,
                progress=progress,
            )
            if has_more:
                await enqueue_enrichment(
                    project_id,
                    index_generation,
                    batch_seq=batch_seq,
                    step="embeddings",
                    offset=next_offset,
                    dedup=False,
                )
            else:
                await enqueue_enrichment(
                    project_id,
                    index_generation,
                    batch_seq=batch_seq,
                    step="chunk_embeddings",
                    offset=0,
                    dedup=False,
                )
            return

        if step == "chunk_embeddings":
            if not settings.enrichment_legacy_sequential_enabled:
                logger.info(
                    "index.enrich.legacy_chunk_embeddings_skipped",
                    project_id=str(project_id),
                )
                await enqueue_enrichment(
                    project_id,
                    index_generation,
                    batch_seq=batch_seq,
                    step="graph",
                    offset=0,
                    dedup=False,
                )
                return
            next_offset, has_more = await _run_chunk_embeddings_step(
                ingest=ingest,
                project_id=project_id,
                offset=offset,
                progress=progress,
            )
            if has_more:
                await enqueue_enrichment(
                    project_id,
                    index_generation,
                    batch_seq=batch_seq,
                    step="chunk_embeddings",
                    offset=next_offset,
                    dedup=False,
                )
            else:
                await enqueue_enrichment(
                    project_id,
                    index_generation,
                    batch_seq=batch_seq,
                    step="graph",
                    offset=0,
                    dedup=False,
                )
            return

        if step == "graph":
            await _run_graph_step(
                ingest=ingest,
                project_id=project_id,
                batch_seq=batch_seq,
                progress=progress,
            )
            await enqueue_enrichment(
                project_id,
                index_generation,
                batch_seq=batch_seq,
                step="finalize",
                offset=0,
                dedup=False,
            )
            return

        if step == "finalize":
            await _finalize_enrichment(project_id)
            await _clear_dedup(project_id, index_generation)
            return
        logger.warning("index.enrich.unknown_step", project_id=str(project_id), step=step)
    except EnrichmentCancelled:
        await _mark_enrichment_cancelled(project_id, index_generation)
    finally:
        await _release_lock(project_id, lock_token)


async def process_enrichment_queue_once() -> bool:
    redis = get_redis()
    item = await _read_stream(ENRICH_QUEUE)
    if not item:
        return False
    message_id, payload = item
    retry_count = int(payload.get("retry_count", 0))
    project_id = payload.get("project_id")
    index_generation = int(payload.get("index_generation", 0))
    try:
        await _process_enrichment_job(payload)
    except Exception as exc:
        logger.warning(
            "index.enrich.failed",
            project_id=project_id,
            step=payload.get("step"),
            offset=payload.get("offset"),
            retry_count=retry_count,
            error=str(exc),
        )
        if retry_count < MAX_RETRIES:
            delay = RETRY_DELAYS_SEC[min(retry_count, len(RETRY_DELAYS_SEC) - 1)]
            await asyncio.sleep(delay)
            payload["retry_count"] = retry_count + 1
            await redis.xadd(ENRICH_QUEUE, {"payload": json.dumps(payload)})
            logger.info(
                "index.enrich.requeued",
                project_id=project_id,
                retry_count=payload["retry_count"],
                step=payload.get("step"),
                offset=payload.get("offset"),
            )
        else:
            payload["final_error"] = str(exc)[:2000]
            await redis.xadd(ENRICH_DLQ, {"payload": json.dumps(payload)})
            if project_id:
                await _mark_enrichment_failed(UUID(project_id), str(exc), index_generation)
            logger.error("index.enrich.dlq", project_id=project_id)
    await redis.xack(ENRICH_QUEUE, _group_name(ENRICH_QUEUE), message_id)
    return True


def _context_paths_from_payload(payload: dict) -> list[str]:
    paths = list(payload.get("file_paths") or [])
    if not paths:
        file_path = payload.get("file_path")
        if file_path:
            paths = [str(file_path)]
    return [p for p in paths if p]


async def _process_chunk_context_batch_job(payload: dict) -> None:
    project_id = UUID(payload["project_id"])
    file_paths = _context_paths_from_payload(payload)
    if not file_paths:
        return

    lock_tokens: list[tuple[str, str]] = []
    for file_path in file_paths:
        lock_token = await _acquire_file_lock(project_id, file_path)
        if lock_token is None:
            for path, token in lock_tokens:
                await _release_file_lock(project_id, path, token)
            await asyncio.sleep(1)
            redis = get_redis()
            await _ensure_group(ENRICH_CHUNK_CONTEXT_QUEUE)
            await redis.xadd(
                ENRICH_CHUNK_CONTEXT_QUEUE,
                {"payload": json.dumps({**payload, "retry_count": payload.get("retry_count", 0)})},
            )
            return
        lock_tokens.append((file_path, lock_token))

    started = datetime.now(UTC)
    failed_paths: list[str] = []
    try:
        root_path = await _project_root_path(project_id)
        ingest = IngestService(get_intelligence_repository())
        await ingest.apply_chunk_contexts_batch(
            project_id=project_id,
            file_paths=file_paths,
            root_path=root_path,
            file_cache=_get_file_content_cache(),
        )
        intel_repo = get_intelligence_repository()
        redis = get_redis()
        pending_key = _pending_set_key(ENRICH_CHUNK_CONTEXT_QUEUE, project_id)
        for file_path in file_paths:
            chunks = intel_repo.list_chunks_for_file_path(str(project_id), file_path)
            failed_count = sum(1 for c in chunks if c.get("context_status") == "failed")
            if failed_count:
                failed_paths.append(file_path)
            embed_ids = [
                c["chunk_id"]
                for c in chunks
                if c.get("context_status") in ("ready", "skipped")
                and c.get("vector_status") != "ready"
            ]
            if embed_ids:
                await enqueue_chunk_embeddings(project_id, embed_ids)
            await redis.srem(pending_key, file_path)
        elapsed_ms = int((datetime.now(UTC) - started).total_seconds() * 1000)
        logger.info(
            "index.enrich.context_batch_done",
            project_id=str(project_id),
            file_count=len(file_paths),
            failed_files=len(failed_paths),
            elapsed_ms=elapsed_ms,
            llm_model=getattr(settings, "contextual_enrichment_model", ""),
        )
        await update_enrichment_progress(
            project_id, stage="chunk_contexts", delta=len(file_paths)
        )
        if failed_paths:
            await enqueue_chunk_context_files(project_id, file_paths=failed_paths)
    finally:
        for file_path, lock_token in lock_tokens:
            await _release_file_lock(project_id, file_path, lock_token)


async def _process_chunk_context_file_job(payload: dict) -> None:
    """Backward-compatible alias for single- or multi-file context jobs."""
    await _process_chunk_context_batch_job(payload)


async def _process_symbol_embed_job(payload: dict) -> None:
    project_id = UUID(payload["project_id"])
    symbol_ids = list(payload.get("symbol_ids") or [])
    if not symbol_ids:
        return
    intel_repo = get_intelligence_repository()
    symbols = intel_repo.list_symbols_by_ids(str(project_id), symbol_ids)
    if not symbols:
        await get_redis().srem(
            _pending_set_key(ENRICH_SYMBOL_QUEUE, project_id), *symbol_ids
        )
        return
    ingest = IngestService(intel_repo)
    await ingest.apply_embeddings_chunk(project_id=project_id, symbols=symbols)
    await update_enrichment_progress(project_id, stage="embeddings", delta=len(symbols))
    await get_redis().srem(
        _pending_set_key(ENRICH_SYMBOL_QUEUE, project_id), *symbol_ids
    )
    refreshed = intel_repo.list_symbols_by_ids(str(project_id), symbol_ids)
    stale_ids: list[str] = []
    for sym in refreshed:
        current_hash = sha256_text(
            build_embed_text(
                qualified_name=sym["qualified_name"],
                signature=sym.get("signature"),
                docstring=sym.get("docstring"),
                summary=sym.get("summary"),
                file_path=sym.get("file_path"),
                body_snippet=sym.get("body_snippet"),
            )
        )
        if sym.get("vector_status") != "ready" or sym.get("embed_text_hash") != current_hash:
            stale_ids.append(sym["symbol_id"])
    if stale_ids:
        intel_repo.mark_symbol_vectors_pending(str(project_id), stale_ids)
        await enqueue_symbol_embeddings(project_id, stale_ids)


async def _process_chunk_embed_job(payload: dict) -> None:
    project_id = UUID(payload["project_id"])
    chunk_ids = list(payload.get("chunk_ids") or [])
    if not chunk_ids:
        return
    intel_repo = get_intelligence_repository()
    chunks = intel_repo.list_chunks_by_ids(str(project_id), chunk_ids)
    if not chunks:
        await get_redis().srem(
            _pending_set_key(ENRICH_CHUNK_QUEUE, project_id), *chunk_ids
        )
        return
    contextual = getattr(settings, "contextual_enrichment_enabled", True)
    if contextual:
        ready_chunks = [
            c for c in chunks if c.get("context_status") in ("ready", "skipped")
        ]
        not_ready = [cid for cid in chunk_ids if cid not in {c["chunk_id"] for c in ready_chunks}]
        if not_ready:
            await get_redis().srem(
                _pending_set_key(ENRICH_CHUNK_QUEUE, project_id), *not_ready
            )
        chunks = ready_chunks
        if not chunks:
            return
        chunk_ids = [c["chunk_id"] for c in chunks]
    ingest = IngestService(intel_repo)
    await ingest.apply_chunk_embeddings_subset(project_id=project_id, chunks=chunks)
    await update_enrichment_progress(
        project_id, stage="chunk_embeddings", delta=len(chunks)
    )
    await get_redis().srem(
        _pending_set_key(ENRICH_CHUNK_QUEUE, project_id), *chunk_ids
    )


async def _process_summary_job(payload: dict) -> None:
    project_id = UUID(payload["project_id"])
    symbol_ids = list(payload.get("symbol_ids") or [])
    if not symbol_ids:
        return
    intel_repo = get_intelligence_repository()
    symbols = intel_repo.list_symbols_by_ids(str(project_id), symbol_ids)
    if not symbols:
        await get_redis().srem(
            _pending_set_key(ENRICH_SUMMARY_QUEUE, project_id), *symbol_ids
        )
        return
    ingest = IngestService(intel_repo)
    try:
        summarized = await ingest.summarize_symbols_subset(
            project_id=project_id, symbols=symbols
        )
    except Exception:
        # Keep unresolved IDs in the pending set; free completed ones for progress.
        refreshed = intel_repo.list_symbols_by_ids(str(project_id), symbol_ids)
        done_ids = [sym["symbol_id"] for sym in refreshed if sym.get("summary")]
        if done_ids:
            await get_redis().srem(
                _pending_set_key(ENRICH_SUMMARY_QUEUE, project_id), *done_ids
            )
            await enqueue_symbol_embeddings(project_id, done_ids)
            await update_enrichment_progress(
                project_id, stage="summaries", delta=len(done_ids)
            )
        raise
    if summarized:
        await update_enrichment_progress(project_id, stage="summaries", delta=summarized)
        refreshed = [sym["symbol_id"] for sym in symbols if sym.get("summary")]
        await enqueue_symbol_embeddings(project_id, refreshed)
    await get_redis().srem(
        _pending_set_key(ENRICH_SUMMARY_QUEUE, project_id), *symbol_ids
    )


def _is_transient_infra_error(exc: BaseException) -> bool:
    text = str(exc).lower()
    transient_needles = (
        "timeout reading from redis",
        "connection reset by peer",
        "connection refused",
        "temporarily unavailable",
        "broken pipe",
        "socket timeout",
        "timed out",
    )
    if "llm summary" in text:
        return False
    return any(needle in text for needle in transient_needles)


async def _narrow_summary_retry_payload(payload: dict) -> dict:
    """Retry only symbols that still need a summary."""
    project_id = payload.get("project_id")
    symbol_ids = list(payload.get("symbol_ids") or [])
    if not project_id or not symbol_ids:
        return payload
    intel_repo = get_intelligence_repository()
    symbols = intel_repo.list_symbols_by_ids(str(project_id), symbol_ids)
    still = [
        sym["symbol_id"]
        for sym in symbols
        if not sym.get("summary")
        and not sym.get("docstring")
        and len(sym.get("signature") or "") >= 80
    ]
    narrowed = dict(payload)
    narrowed["symbol_ids"] = still or symbol_ids
    return narrowed


async def _process_graph_job(payload: dict) -> None:
    project_id = UUID(payload["project_id"])
    expected_generation = int(payload.get("index_generation") or 0)
    batch_seq = payload.get("batch_seq")
    if batch_seq is not None:
        batch_seq = int(batch_seq)
    async with async_session_factory() as session:
        project = await ProjectRepository(session).get_by_id(project_id)
        if project is None:
            await _release_pending_payload(ENRICH_GRAPH_QUEUE, payload)
            return
        current_generation = project.index_generation
        current_status = project.index_status
    if expected_generation and current_generation != expected_generation:
        await _release_pending_payload(ENRICH_GRAPH_QUEUE, payload)
        if current_status != IndexStatus.INDEXING_STRUCTURAL.value:
            await schedule_semantic_enrichment(
                project_id, current_generation, batch_seq=batch_seq
            )
        return
    intel_repo = get_intelligence_repository()
    if intel_repo.count_semantic_lag(str(project_id)) > 0:
        await asyncio.sleep(2)
        await get_redis().xadd(ENRICH_GRAPH_QUEUE, {"payload": json.dumps(payload)})
        return
    ingest = IngestService(intel_repo)
    ingest.run_graph_analysis(project_id, batch_seq=batch_seq)
    async with async_session_factory() as session:
        project = await ProjectRepository(session).get_by_id(project_id)
        generation_changed = (
            project is None
            or (expected_generation and project.index_generation != expected_generation)
        )
        current_generation = project.index_generation if project else expected_generation
        current_status = project.index_status if project else None
    if generation_changed or intel_repo.count_semantic_lag(str(project_id)) > 0:
        await _release_pending_payload(ENRICH_GRAPH_QUEUE, payload)
        if project is not None and current_status != IndexStatus.INDEXING_STRUCTURAL.value:
            await schedule_semantic_enrichment(
                project_id, current_generation, batch_seq=batch_seq
            )
        return
    await update_enrichment_progress(project_id, stage="graph", delta=1, offset=0)
    finalized = await _finalize_enrichment(
        project_id,
        expected_generation=expected_generation if expected_generation else None,
    )
    if not finalized:
        await _release_pending_payload(ENRICH_GRAPH_QUEUE, payload)
        await schedule_semantic_enrichment(
            project_id, current_generation, batch_seq=batch_seq
        )
        return
    await get_redis().srem(
        _pending_set_key(ENRICH_GRAPH_QUEUE, project_id), "graph"
    )


# Enrichment runs unattended, so usage is billed to the project owner rather
# than to whoever happened to trigger the index. Memberships change rarely, so
# the lookup is memoised per worker process.
_BILLING_CACHE_TTL_SEC = 600
_billing_cache: dict[str, tuple[float, tuple[str | None, str | None]]] = {}


async def _project_billing_identity(project_id: str) -> tuple[str | None, str | None]:
    """Return ``(owner_user_id, org_id)`` for a project, or ``(None, None)``."""
    cached = _billing_cache.get(project_id)
    now = time.monotonic()
    if cached is not None and now - cached[0] < _BILLING_CACHE_TTL_SEC:
        return cached[1]
    identity: tuple[str | None, str | None] = (None, None)
    try:
        from sqlalchemy import select

        from app.db.models.organization import OrganizationMembership

        async with async_session_factory() as session:
            owner_id = (
                await session.execute(
                    select(Project.user_id).where(Project.id == UUID(project_id))
                )
            ).scalar_one_or_none()
            org_id = None
            if owner_id is not None:
                org_id = (
                    await session.execute(
                        select(OrganizationMembership.organization_id)
                        .where(OrganizationMembership.user_id == owner_id)
                        .limit(1)
                    )
                ).scalar_one_or_none()
            identity = (
                str(owner_id) if owner_id else None,
                str(org_id) if org_id else None,
            )
    except Exception as exc:
        logger.warning("index.enrich.billing_identity_failed", project_id=project_id, error=str(exc))
        if cached is not None:
            return cached[1]
    _billing_cache[project_id] = (now, identity)
    return identity


async def _dispatch_enrichment_job(queue: str, payload: dict[str, Any]) -> None:
    """Run one enrichment job with its Vertex usage attributed to the owner."""
    project_id = payload.get("project_id")
    user_id, org_id = (
        await _project_billing_identity(str(project_id)) if project_id else (None, None)
    )
    with usage_scope(
        project_id=str(project_id) if project_id else None,
        user_id=user_id,
        org_id=org_id,
        billing_actor=BILLING_ACTOR_SYSTEM,
    ):
        if queue == ENRICH_SYMBOL_QUEUE:
            await _process_symbol_embed_job(payload)
        elif queue == ENRICH_CHUNK_QUEUE:
            await _process_chunk_embed_job(payload)
        elif queue == ENRICH_SUMMARY_QUEUE:
            await _process_summary_job(payload)
        elif queue == ENRICH_GRAPH_QUEUE:
            await _process_graph_job(payload)
        elif queue == ENRICH_CHUNK_CONTEXT_QUEUE:
            await _process_chunk_context_file_job(payload)
        else:
            await _process_enrichment_job(payload)


async def process_enrichment_queues_once(queues: list[str] | None = None) -> bool:
    redis = get_redis()
    active_queues = queues or [
        ENRICH_SYMBOL_QUEUE,
        ENRICH_CHUNK_QUEUE,
        ENRICH_CHUNK_CONTEXT_QUEUE,
        ENRICH_SUMMARY_QUEUE,
        ENRICH_GRAPH_QUEUE,
        ENRICH_QUEUE,
    ]
    queue = None
    message_id = None
    payload: dict[str, Any] | None = None
    for candidate in active_queues:
        item = await _read_stream(candidate)
        if item:
            message_id, payload = item
            queue = candidate
            break
    if not payload or not queue or not message_id:
        return False
    retry_count = int(payload.get("retry_count", 0))
    project_id = payload.get("project_id")
    try:
        await _dispatch_enrichment_job(queue, payload)
    except Exception as exc:
        logger.warning(
            "index.enrich.failed",
            project_id=project_id,
            step=payload.get("step"),
            retry_count=retry_count,
            error=str(exc),
        )
        transient = _is_transient_infra_error(exc)
        max_retries = MAX_RETRIES + 2 if transient else MAX_RETRIES
        if retry_count < max_retries:
            delay = RETRY_DELAYS_SEC[min(retry_count, len(RETRY_DELAYS_SEC) - 1)]
            if transient:
                delay = min(delay + 5, 120)
            await asyncio.sleep(delay)
            retry_payload = dict(payload)
            retry_payload["retry_count"] = retry_count + 1
            if queue == ENRICH_SUMMARY_QUEUE:
                retry_payload = await _narrow_summary_retry_payload(retry_payload)
            await redis.xadd(queue, {"payload": json.dumps(retry_payload)})
            logger.info(
                "index.enrich.requeued",
                project_id=project_id,
                retry_count=retry_payload["retry_count"],
                transient=transient,
                symbol_count=len(retry_payload.get("symbol_ids") or []),
            )
        else:
            payload["final_error"] = str(exc)[:2000]
            await redis.xadd(ENRICH_DLQ, {"payload": json.dumps(payload)})
            await _release_pending_payload(queue, payload)
            if project_id:
                await _mark_enrichment_failed(UUID(project_id), str(exc), payload.get("index_generation", 0))
            logger.error("index.enrich.dlq", project_id=project_id)
    await redis.xack(queue, _group_name(queue), message_id)
    return True


async def reconcile_stale_enrichment() -> int:
    cutoff = datetime.now(UTC) - timedelta(seconds=settings.enrich_stale_after_sec)
    redis = get_redis()
    async with async_session_factory() as session:
        from sqlalchemy import or_, select

        stmt = select(Project).where(
            Project.index_status == IndexStatus.INDEXING_SEMANTIC.value,
            or_(
                Project.enrichment_heartbeat_at.is_(None),
                Project.enrichment_heartbeat_at < cutoff,
            ),
        )
        result = await session.execute(stmt)
        projects = list(result.scalars().all())

    requeued = 0
    for project in projects:
        if project.index_cancelled_at is not None:
            continue
        lock_key = _lock_key(project.id)
        if await redis.exists(lock_key):
            # Heartbeat is stale: the holder is hung or dead. Clear so work can resume.
            await redis.delete(lock_key)
            logger.warning(
                "index.enrich.cleared_stale_lock",
                project_id=str(project.id),
                heartbeat_at=str(project.enrichment_heartbeat_at),
            )
        await _clear_dedup(project.id, project.index_generation)
        await _clear_pending_project(project.id)
        await schedule_semantic_enrichment(
            project.id, index_generation=project.index_generation, batch_seq=None
        )
        logger.warning(
            "index.enrich.requeued_stale_project",
            project_id=str(project.id),
            heartbeat_at=str(project.enrichment_heartbeat_at),
        )
        requeued += 1
    if requeued:
        logger.warning("index.enrich.requeued_stale", count=requeued)
    return requeued


async def enrichment_worker_loop(
    *, run_recovery: bool = True, queues: list[str] | None = None
) -> None:
    logger.info("index.enrich.worker_started", recovery=run_recovery, queues=queues)
    # Warm embedder at boot so HF download / OOM happens before accepting jobs.
    try:
        from app.intelligence.embedder import get_embedder_state

        get_embedder_state()
        logger.info("index.enrich.embedder_warm")
    except Exception as exc:
        logger.warning("index.enrich.embedder_warm_failed", error=str(exc))

    # After crash/restart, heartbeats may still look fresh while the queue job was lost.
    # Requeue any semantic project with no lock (vector upserts are idempotent).
    if run_recovery:
        try:
            await resume_abandoned_enrichment()
        except Exception as exc:
            logger.warning("index.enrich.startup_resume_failed", error=str(exc))

    last_watchdog = datetime.now(UTC)
    idle_loops = 0
    while True:
        try:
            processed = await process_enrichment_queues_once(queues)
            now = datetime.now(UTC)
            if (
                run_recovery
                and (now - last_watchdog).total_seconds()
                >= settings.enrich_watchdog_interval_sec
            ):
                await reconcile_stale_enrichment()
                last_watchdog = now
            if not processed:
                idle_loops += 1
                if idle_loops >= 30:
                    await _recover_stuck_messages(queues)
                    idle_loops = 0
                await asyncio.sleep(1)
            else:
                idle_loops = 0
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("index.enrich.worker_error", error=str(exc))
            await asyncio.sleep(2)


async def _recover_stuck_messages(queues: list[str] | None = None) -> int:
    redis = get_redis()
    active_queues = queues or [
        ENRICH_SYMBOL_QUEUE,
        ENRICH_CHUNK_QUEUE,
        ENRICH_CHUNK_CONTEXT_QUEUE,
        ENRICH_SUMMARY_QUEUE,
        ENRICH_GRAPH_QUEUE,
        ENRICH_QUEUE,
    ]
    recovered = 0
    for queue in active_queues:
        await _ensure_group(queue)
        group = _group_name(queue)
        consumer = _consumer_name()
        try:
            stream, entries, _ = await redis.xautoclaim(
                queue,
                group,
                consumer,
                min_idle_time=RECOVER_IDLE_MS,
                start_id="0-0",
                count=10,
            )
        except Exception:
            continue
        for message_id, fields in entries:
            payload_raw = _normalize_redis_value(fields.get("payload"))
            if not payload_raw:
                await redis.xack(queue, group, message_id)
                continue
            await redis.xadd(queue, {"payload": payload_raw})
            await redis.xack(queue, group, message_id)
            recovered += 1
    if recovered:
        logger.warning("index.enrich.recovered", count=recovered)
    return recovered


async def resume_abandoned_enrichment() -> int:
    """Requeue indexing_semantic projects that hold no lock (lost mid-job after crash)."""
    redis = get_redis()
    async with async_session_factory() as session:
        from sqlalchemy import select

        stmt = select(Project).where(Project.index_status == IndexStatus.INDEXING_SEMANTIC.value)
        result = await session.execute(stmt)
        projects = list(result.scalars().all())

    requeued = 0
    for project in projects:
        if project.index_cancelled_at is not None:
            continue
        # This process just started: any pre-existing lock is orphaned (previous crash).
        if await redis.exists(_lock_key(project.id)):
            await redis.delete(_lock_key(project.id))
            logger.warning(
                "index.enrich.cleared_orphan_lock",
                project_id=str(project.id),
            )
        await _clear_dedup(project.id, project.index_generation)
        await _clear_pending_project(project.id)
        await schedule_semantic_enrichment(
            project.id, index_generation=project.index_generation, batch_seq=None
        )
        requeued += 1
        logger.warning(
            "index.enrich.startup_resume",
            project_id=str(project.id),
        )
    if requeued:
        logger.warning("index.enrich.startup_resumed", count=requeued)
    return requeued


_worker_task: asyncio.Task | None = None


def start_enrichment_worker() -> None:
    global _worker_task
    if _worker_task is None or _worker_task.done():
        _worker_task = asyncio.create_task(enrichment_worker_loop())


async def stop_enrichment_worker() -> None:
    global _worker_task
    if _worker_task is not None:
        _worker_task.cancel()
        try:
            await _worker_task
        except asyncio.CancelledError:
            pass
        _worker_task = None
