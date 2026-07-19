from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from app.core.enums import IndexStatus
from app.core.logging import get_logger
from app.db.session import async_session_factory
from app.infrastructure.redis_client import get_redis
from app.intelligence.dependencies import get_intelligence_repository
from app.repositories.project_repository import ProjectRepository
from app.services.project_service import ProjectService

logger = get_logger(__name__)

STRUCTURAL_QUEUE = "index:structural:queue"
STRUCTURAL_DLQ = "index:structural:dlq"
STRUCTURAL_GROUP = "index:structural:group"
STRUCTURAL_CONSUMER_PREFIX = "index:structural:consumer"
STRUCTURAL_PENDING_PREFIX = "index:structural:pending"
STRUCTURAL_UPLOAD_DONE_PREFIX = "index:structural:upload_done"
MAX_RETRIES = 3
RETRY_DELAYS_SEC = (5, 30, 120)
RECOVER_IDLE_MS = 60_000


def _pending_key(project_id: UUID, index_generation: int) -> str:
    return f"{STRUCTURAL_PENDING_PREFIX}:{project_id}:{index_generation}"


def _upload_done_key(project_id: UUID, index_generation: int) -> str:
    return f"{STRUCTURAL_UPLOAD_DONE_PREFIX}:{project_id}:{index_generation}"


def _consumer_name() -> str:
    import os
    import socket

    return f"{STRUCTURAL_CONSUMER_PREFIX}:{socket.gethostname()}:{os.getpid()}"


async def _ensure_structural_group() -> None:
    redis = get_redis()
    try:
        await redis.xgroup_create(
            STRUCTURAL_QUEUE, STRUCTURAL_GROUP, id="0-0", mkstream=True
        )
    except Exception as exc:
        if "BUSYGROUP" not in str(exc):
            raise


def _normalize_redis_value(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, bytes):
        return value.decode()
    return str(value)


async def _incr_pending(project_id: UUID, index_generation: int) -> None:
    redis = get_redis()
    key = _pending_key(project_id, index_generation)
    await redis.incr(key)
    await redis.expire(key, 86400)


async def _decr_pending(project_id: UUID, index_generation: int) -> int:
    redis = get_redis()
    key = _pending_key(project_id, index_generation)
    remaining = int(await redis.decr(key))
    if remaining < 0:
        await redis.set(key, 0, ex=86400)
        return 0
    await redis.expire(key, 86400)
    return remaining


async def structural_pending_count(project_id: UUID, index_generation: int) -> int:
    redis = get_redis()
    raw = await redis.get(_pending_key(project_id, index_generation))
    if raw is None:
        return 0
    try:
        return max(0, int(raw))
    except (TypeError, ValueError):
        return 0


async def mark_structural_upload_complete(
    project_id: UUID,
    index_generation: int,
    *,
    batch_seq: int | None = None,
) -> None:
    """Agent finished uploading batches; enrich only once structural queue is drained."""
    redis = get_redis()
    await redis.set(_upload_done_key(project_id, index_generation), "1", ex=86400)
    await maybe_schedule_enrichment_after_structural(
        project_id,
        index_generation,
        batch_seq=batch_seq,
        last_batch=False,
    )


async def maybe_schedule_enrichment_after_structural(
    project_id: UUID,
    index_generation: int,
    *,
    batch_seq: int | None = None,
    last_batch: bool,
) -> None:
    from app.index.enrichment_queue import ensure_project_enrichment

    pending = await structural_pending_count(project_id, index_generation)
    if pending > 0:
        return
    redis = get_redis()
    upload_done = bool(await redis.exists(_upload_done_key(project_id, index_generation)))
    if not (last_batch or upload_done):
        return
    await ensure_project_enrichment(project_id, index_generation, batch_seq=batch_seq)


async def enqueue_structural_batch(
    *,
    user_id: UUID,
    project_id: UUID,
    batch: dict[str, Any],
) -> None:
    payload = {
        "user_id": str(user_id),
        "project_id": str(project_id),
        "batch": batch,
        "retry_count": 0,
    }
    redis = get_redis()
    index_generation = int(batch.get("index_generation", 0))
    await _incr_pending(project_id, index_generation)
    await _ensure_structural_group()
    await redis.xadd(STRUCTURAL_QUEUE, {"payload": json.dumps(payload)})


async def _mark_structural_failed(project_id: UUID, error: str) -> None:
    async with async_session_factory() as session:
        repo = ProjectRepository(session)
        project = await repo.get_by_id(project_id)
        if project is None:
            return
        project.index_status = IndexStatus.FAILED.value
        project.index_error = f"Structural ingest failed: {error}"[:4096]
        project.last_synced_at = datetime.now(UTC)
        await session.commit()


async def _process_structural_job(payload: dict[str, Any]) -> tuple[bool, int | None]:
    project_id = UUID(payload["project_id"])
    user_id = UUID(payload["user_id"])
    batch = payload["batch"]
    batch_generation = int(batch.get("index_generation", 0))
    last_batch = False
    batch_seq: int | None = int(batch["batch_seq"]) if batch.get("batch_seq") is not None else None

    try:
        async with async_session_factory() as session:
            repo = ProjectRepository(session)
            project = await repo.get_by_id(project_id)
            if project is None:
                return False, batch_seq
            if project.user_id != user_id:
                logger.warning(
                    "index.structural.user_mismatch",
                    project_id=str(project_id),
                    job_user_id=str(user_id),
                    project_user_id=str(project.user_id),
                )
                return False, batch_seq
            if batch_generation:
                intel_repo = get_intelligence_repository()
                last_generation = intel_repo.get_last_index_generation(
                    str(project_id), source_stream="agent"
                )
                if last_generation > batch_generation:
                    logger.info(
                        "index.structural.stale_job",
                        project_id=str(project_id),
                        job_generation=batch_generation,
                        project_generation=last_generation,
                        source_stream="agent",
                    )
                    return False, batch_seq
            if project.index_status == IndexStatus.CANCELLED.value:
                logger.info("index.structural.cancelled", project_id=str(project_id))
                return False, batch_seq

            service = ProjectService(repo)
            await service.apply_agent_batch_internal(project, batch=batch)
            await session.commit()
            status = str(batch.get("status") or "")
            last_batch = (not batch.get("has_more")) and status == IndexStatus.READY_STRUCTURAL.value
            return last_batch, batch_seq
    finally:
        await _decr_pending(project_id, batch_generation)


async def process_structural_queue_once() -> bool:
    redis = get_redis()
    await _ensure_structural_group()
    consumer = _consumer_name()
    item = await redis.xreadgroup(
        STRUCTURAL_GROUP,
        consumer,
        streams={STRUCTURAL_QUEUE: ">"},
        count=1,
        block=1000,
    )
    if not item:
        return False
    _, entries = item[0]
    message_id, fields = entries[0]
    payload_raw = _normalize_redis_value(fields.get("payload"))
    if not payload_raw:
        await redis.xack(STRUCTURAL_QUEUE, STRUCTURAL_GROUP, message_id)
        return True
    payload = json.loads(payload_raw)
    retry_count = int(payload.get("retry_count", 0))
    project_id = payload.get("project_id")
    batch = payload.get("batch") or {}
    index_generation = int(batch.get("index_generation", 0))
    try:
        last_batch, batch_seq = await _process_structural_job(payload)
    except Exception as exc:
        # Job already decremented pending in finally; re-incr when re-queueing.
        logger.warning(
            "index.structural.failed",
            project_id=project_id,
            retry_count=retry_count,
            error=str(exc),
        )
        if retry_count < MAX_RETRIES:
            delay = RETRY_DELAYS_SEC[min(retry_count, len(RETRY_DELAYS_SEC) - 1)]
            await asyncio.sleep(delay)
            payload["retry_count"] = retry_count + 1
            if project_id:
                await _incr_pending(UUID(project_id), index_generation)
            await redis.xadd(STRUCTURAL_QUEUE, {"payload": json.dumps(payload)})
            logger.info(
                "index.structural.requeued",
                project_id=project_id,
                retry_count=payload["retry_count"],
            )
        else:
            payload["final_error"] = str(exc)[:2000]
            await redis.xadd(STRUCTURAL_DLQ, {"payload": json.dumps(payload)})
            if project_id:
                await _mark_structural_failed(UUID(project_id), str(exc))
                await maybe_schedule_enrichment_after_structural(
                    UUID(project_id),
                    index_generation,
                    batch_seq=int(batch["batch_seq"]) if batch.get("batch_seq") is not None else None,
                    last_batch=False,
                )
            logger.error("index.structural.dlq", project_id=project_id)
        await redis.xack(STRUCTURAL_QUEUE, STRUCTURAL_GROUP, message_id)
        return True

    if project_id:
        await maybe_schedule_enrichment_after_structural(
            UUID(project_id),
            index_generation,
            batch_seq=batch_seq,
            last_batch=last_batch,
        )
    await redis.xack(STRUCTURAL_QUEUE, STRUCTURAL_GROUP, message_id)
    return True


async def _recover_stuck_messages() -> int:
    redis = get_redis()
    await _ensure_structural_group()
    consumer = _consumer_name()
    recovered = 0
    try:
        stream, entries, _ = await redis.xautoclaim(
            STRUCTURAL_QUEUE,
            STRUCTURAL_GROUP,
            consumer,
            min_idle_time=RECOVER_IDLE_MS,
            start_id="0-0",
            count=10,
        )
    except Exception:
        return 0
    for message_id, fields in entries:
        payload_raw = _normalize_redis_value(fields.get("payload"))
        if not payload_raw:
            await redis.xack(STRUCTURAL_QUEUE, STRUCTURAL_GROUP, message_id)
            continue
        await redis.xadd(STRUCTURAL_QUEUE, {"payload": payload_raw})
        await redis.xack(STRUCTURAL_QUEUE, STRUCTURAL_GROUP, message_id)
        recovered += 1
    if recovered:
        logger.warning("index.structural.recovered", count=recovered)
    return recovered


async def structural_worker_loop() -> None:
    logger.info("index.structural.worker_started")
    idle_loops = 0
    while True:
        try:
            processed = await process_structural_queue_once()
            if not processed:
                idle_loops += 1
                if idle_loops >= 30:
                    await _recover_stuck_messages()
                    idle_loops = 0
                await asyncio.sleep(1)
            else:
                idle_loops = 0
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("index.structural.worker_error", error=str(exc))
            await asyncio.sleep(2)
