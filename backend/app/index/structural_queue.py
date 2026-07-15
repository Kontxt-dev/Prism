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
from app.repositories.project_repository import ProjectRepository
from app.services.project_service import ProjectService

logger = get_logger(__name__)

STRUCTURAL_QUEUE = "index:structural:queue"
STRUCTURAL_DLQ = "index:structural:dlq"
STRUCTURAL_PENDING_PREFIX = "index:structural:pending"
STRUCTURAL_UPLOAD_DONE_PREFIX = "index:structural:upload_done"
MAX_RETRIES = 3
RETRY_DELAYS_SEC = (5, 30, 120)


def _pending_key(project_id: UUID, index_generation: int) -> str:
    return f"{STRUCTURAL_PENDING_PREFIX}:{project_id}:{index_generation}"


def _upload_done_key(project_id: UUID, index_generation: int) -> str:
    return f"{STRUCTURAL_UPLOAD_DONE_PREFIX}:{project_id}:{index_generation}"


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
    await redis.rpush(STRUCTURAL_QUEUE, json.dumps(payload))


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
            if batch_generation and project.index_generation > batch_generation:
                logger.info(
                    "index.structural.stale_job",
                    project_id=str(project_id),
                    job_generation=batch_generation,
                    project_generation=project.index_generation,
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
    item = await redis.blpop(STRUCTURAL_QUEUE, timeout=1)
    if not item:
        return False

    _, payload_raw = item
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
            await redis.rpush(STRUCTURAL_QUEUE, json.dumps(payload))
            logger.info(
                "index.structural.requeued",
                project_id=project_id,
                retry_count=payload["retry_count"],
            )
        else:
            payload["final_error"] = str(exc)[:2000]
            await redis.rpush(STRUCTURAL_DLQ, json.dumps(payload))
            if project_id:
                await _mark_structural_failed(UUID(project_id), str(exc))
                await maybe_schedule_enrichment_after_structural(
                    UUID(project_id),
                    index_generation,
                    batch_seq=int(batch["batch_seq"]) if batch.get("batch_seq") is not None else None,
                    last_batch=False,
                )
            logger.error("index.structural.dlq", project_id=project_id)
        return True

    if project_id:
        await maybe_schedule_enrichment_after_structural(
            UUID(project_id),
            index_generation,
            batch_seq=batch_seq,
            last_batch=last_batch,
        )
    return True


async def structural_worker_loop() -> None:
    logger.info("index.structural.worker_started")
    while True:
        try:
            processed = await process_structural_queue_once()
            if not processed:
                await asyncio.sleep(1)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("index.structural.worker_error", error=str(exc))
            await asyncio.sleep(2)
