from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from app.config import settings
from app.core.enums import IndexStatus
from app.core.logging import get_logger
from app.db.session import async_session_factory
from app.index.metrics import BatchLatencyTracker, measure_pending_set_size
from app.infrastructure.redis_client import get_redis
from app.intelligence.dependencies import get_intelligence_repository
from app.repositories.project_repository import ProjectRepository
from app.services.project_service import ProjectService

logger = get_logger(__name__)

STRUCTURAL_QUEUE = "index:structural:queue"
STRUCTURAL_DLQ = "index:structural:dlq"
STRUCTURAL_GROUP = "index:structural:group"
STRUCTURAL_CONSUMER_PREFIX = "index:structural:consumer"
STRUCTURAL_PENDING_PREFIX = "index:structural:pending_set"
STRUCTURAL_UPLOAD_DONE_PREFIX = "index:structural:upload_done"
MAX_RETRIES = 3
RETRY_DELAYS_SEC = (5, 30, 120)


def _pending_set_key(project_id: UUID, index_generation: int) -> str:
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


async def _add_pending(project_id: UUID, index_generation: int, message_id: str) -> None:
    """Add message to pending SET. Atomic and drift-proof."""
    redis = get_redis()
    key = _pending_set_key(project_id, index_generation)
    await redis.sadd(key, message_id)
    await redis.expire(key, 86400)


async def _remove_pending(project_id: UUID, index_generation: int, message_id: str) -> int:
    """Remove message from pending SET and return remaining count. Atomic."""
    redis = get_redis()
    key = _pending_set_key(project_id, index_generation)
    await redis.srem(key, message_id)
    remaining = await redis.scard(key)
    await redis.expire(key, 86400)
    return remaining


async def structural_pending_count(project_id: UUID, index_generation: int) -> int:
    """Get pending count from SET. Accurate and drift-proof."""
    redis = get_redis()
    key = _pending_set_key(project_id, index_generation)
    count = await redis.scard(key)
    return max(0, count)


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
    await _finalize_agent_mirror_if_ready(project_id)
    await ensure_project_enrichment(project_id, index_generation, batch_seq=batch_seq)


async def _finalize_agent_mirror_if_ready(project_id: UUID) -> None:
    """After structural ingest drains, prepare agent mirror for Zoekt indexing."""
    from app.core.enums import ProjectSource
    from app.intelligence.agent_mirror import finalize_agent_mirror

    async with async_session_factory() as session:
        repo = ProjectRepository(session)
        project = await repo.get_by_id(project_id)
        if project is None or project.source != ProjectSource.AGENT.value:
            return
        if getattr(project, "is_overlay", False):
            return
        await asyncio.to_thread(
            finalize_agent_mirror,
            user_id=str(project.user_id),
            project_id=str(project.id),
            display_name=project.name,
        )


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
    await _ensure_structural_group()
    message_id = await redis.xadd(STRUCTURAL_QUEUE, {"payload": json.dumps(payload)})
    await _add_pending(project_id, index_generation, message_id)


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


async def _process_structural_job(
    payload: dict[str, Any],
    message_id: str,
) -> tuple[bool, int | None]:
    project_id = UUID(payload["project_id"])
    user_id = UUID(payload["user_id"])
    batch = payload["batch"]
    batch_generation = int(batch.get("index_generation", 0))
    last_batch = False
    batch_seq: int | None = int(batch["batch_seq"]) if batch.get("batch_seq") is not None else None
    # True when the job is finished (applied or intentionally skipped) and the
    # pending SET entry for this message_id may be removed. False on crash so a
    # requeue can keep generation membership accurate.
    drop_pending = False

    try:
        async with async_session_factory() as session:
            repo = ProjectRepository(session)
            project = await repo.get_by_id(project_id)
            if project is None:
                drop_pending = True
                return False, batch_seq
            if project.user_id != user_id:
                logger.warning(
                    "index.structural.user_mismatch",
                    project_id=str(project_id),
                    job_user_id=str(user_id),
                    project_user_id=str(project.user_id),
                )
                drop_pending = True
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
                    drop_pending = True
                    return False, batch_seq
            if project.index_status == IndexStatus.CANCELLED.value:
                logger.info("index.structural.cancelled", project_id=str(project_id))
                drop_pending = True
                return False, batch_seq

            service = ProjectService(repo)
            await service.apply_agent_batch_internal(project, batch=batch)
            await session.commit()
            status = str(batch.get("status") or "")
            last_batch = (not batch.get("has_more")) and status == IndexStatus.READY_STRUCTURAL.value
            drop_pending = True
            return last_batch, batch_seq
    finally:
        if drop_pending:
            # Remove only after successful apply or intentional skip — never on
            # apply failure, so enrichment cannot start while a batch is missing.
            await _remove_pending(project_id, batch_generation, message_id)


async def process_structural_queue_once(*, job_timeout_sec: int = 300) -> bool:
    """Process one message from the structural queue with soft deadline."""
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
    batch_seq = batch.get("batch_seq")
    
    # Start tracking batch latency
    latency_tracker = None
    if project_id and batch_seq is not None:
        latency_tracker = BatchLatencyTracker(UUID(project_id), int(batch_seq))
    
    try:
        last_batch, batch_seq = await asyncio.wait_for(
            _process_structural_job(payload, message_id),
            timeout=job_timeout_sec,
        )
        # Record successful completion
        if latency_tracker:
            latency_tracker.complete(success=True)
    except asyncio.TimeoutError as exc:
        # Record timeout failure
        if latency_tracker:
            latency_tracker.complete(success=False)
        error_msg = f"Job timeout after {job_timeout_sec}s"
        logger.warning(
            "index.structural.timeout",
            project_id=project_id,
            retry_count=retry_count,
            timeout_sec=job_timeout_sec,
        )
        if retry_count < MAX_RETRIES:
            delay = RETRY_DELAYS_SEC[min(retry_count, len(RETRY_DELAYS_SEC) - 1)]
            await asyncio.sleep(delay)
            payload["retry_count"] = retry_count + 1
            new_message_id = await redis.xadd(STRUCTURAL_QUEUE, {"payload": json.dumps(payload)})
            if project_id:
                await _remove_pending(UUID(project_id), index_generation, message_id)
                await _add_pending(UUID(project_id), index_generation, new_message_id)
            logger.info(
                "index.structural.requeued",
                project_id=project_id,
                retry_count=payload["retry_count"],
            )
        else:
            payload["final_error"] = error_msg
            await redis.xadd(STRUCTURAL_DLQ, {"payload": json.dumps(payload)})
            if project_id:
                await _remove_pending(UUID(project_id), index_generation, message_id)
                await _mark_structural_failed(UUID(project_id), error_msg)
                await maybe_schedule_enrichment_after_structural(
                    UUID(project_id),
                    index_generation,
                    batch_seq=int(batch["batch_seq"]) if batch.get("batch_seq") is not None else None,
                    last_batch=False,
                )
            logger.error("index.structural.dlq_timeout", project_id=project_id, timeout_sec=job_timeout_sec)
        await redis.xack(STRUCTURAL_QUEUE, STRUCTURAL_GROUP, message_id)
        return True
    except Exception as exc:
        from app.intelligence.errors import BatchSequenceGapError

        # Record general failure
        if latency_tracker:
            latency_tracker.complete(success=False)

        # Gap errors mean a predecessor batch is missing — requeue WITHOUT burning
        # retries so ordering can recover when the missing batch is applied.
        if isinstance(exc, BatchSequenceGapError):
            logger.warning(
                "index.structural.sequence_gap",
                project_id=project_id,
                error=str(exc),
            )
            await asyncio.sleep(2)
            new_message_id = await redis.xadd(
                STRUCTURAL_QUEUE, {"payload": json.dumps(payload)}
            )
            if project_id:
                await _remove_pending(UUID(project_id), index_generation, message_id)
                await _add_pending(UUID(project_id), index_generation, new_message_id)
            await redis.xack(STRUCTURAL_QUEUE, STRUCTURAL_GROUP, message_id)
            return True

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
            new_message_id = await redis.xadd(STRUCTURAL_QUEUE, {"payload": json.dumps(payload)})
            if project_id:
                # Handoff pending membership to the requeued message — keep the
                # generation blocked until apply succeeds, without orphaning the
                # ACK'd message_id in the SET.
                await _remove_pending(UUID(project_id), index_generation, message_id)
                await _add_pending(UUID(project_id), index_generation, new_message_id)
            logger.info(
                "index.structural.requeued",
                project_id=project_id,
                retry_count=payload["retry_count"],
            )
        else:
            payload["final_error"] = str(exc)[:2000]
            await redis.xadd(STRUCTURAL_DLQ, {"payload": json.dumps(payload)})
            if project_id:
                await _remove_pending(UUID(project_id), index_generation, message_id)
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
    """Recover stuck messages by checking batch ledger and pending-SET membership."""
    redis = get_redis()
    await _ensure_structural_group()
    consumer = _consumer_name()
    recovered = 0
    try:
        stream, entries, _ = await redis.xautoclaim(
            STRUCTURAL_QUEUE,
            STRUCTURAL_GROUP,
            consumer,
            min_idle_time=settings.structural_recover_idle_ms,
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
        try:
            payload = json.loads(payload_raw)
            project_id = payload.get("project_id")
            batch = payload.get("batch") or {}
            index_generation = int(batch.get("index_generation", 0))
            batch_seq = batch.get("batch_seq")
            
            if project_id and batch_seq is not None:
                pid = UUID(project_id)
                pending_key = _pending_set_key(pid, index_generation)
                is_pending = await redis.sismember(pending_key, message_id)
                
                if not is_pending:
                    logger.info(
                        "index.structural.recover_not_pending",
                        message_id=message_id,
                        project_id=project_id,
                        batch_seq=batch_seq,
                    )
                    await redis.xack(STRUCTURAL_QUEUE, STRUCTURAL_GROUP, message_id)
                    continue
                
                intel_repo = get_intelligence_repository()
                already_applied = intel_repo.is_batch_applied(
                    str(project_id), int(batch_seq), source_stream="agent"
                )
                
                if already_applied:
                    logger.info(
                        "index.structural.recover_already_applied",
                        message_id=message_id,
                        project_id=project_id,
                        batch_seq=batch_seq,
                    )
                    await _remove_pending(pid, index_generation, message_id)
                    await redis.xack(STRUCTURAL_QUEUE, STRUCTURAL_GROUP, message_id)
                    continue
            
            new_message_id = await redis.xadd(STRUCTURAL_QUEUE, {"payload": payload_raw})
            if project_id:
                await _add_pending(UUID(project_id), index_generation, new_message_id)
            await redis.xack(STRUCTURAL_QUEUE, STRUCTURAL_GROUP, message_id)
            recovered += 1
        except Exception as exc:
            # Do NOT ACK on unexpected recovery errors — leave the message pending
            # so the next watchdog cycle can retry. Blind ACK orphans pending-set entries.
            logger.warning("index.structural.recover_failed", message_id=message_id, error=str(exc))
    if recovered:
        logger.warning("index.structural.recovered", count=recovered)
    return recovered


async def _watchdog_loop() -> None:
    """Always-on watchdog that runs recovery and metrics collection at configured interval."""
    from app.index.metrics import measure_queue_lag, measure_dlq_depth
    
    logger.info("index.structural.watchdog_started", interval_sec=settings.structural_watchdog_interval_sec)
    while True:
        try:
            await asyncio.sleep(settings.structural_watchdog_interval_sec)
            # Run recovery
            await _recover_stuck_messages()
            # Collect and emit metrics
            try:
                await measure_queue_lag(STRUCTURAL_QUEUE, STRUCTURAL_GROUP)
                await measure_dlq_depth(STRUCTURAL_DLQ)
            except Exception as metrics_exc:
                logger.warning("index.structural.watchdog_metrics_error", error=str(metrics_exc))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("index.structural.watchdog_error", error=str(exc))
            await asyncio.sleep(5)


async def structural_worker_loop() -> None:
    logger.info("index.structural.worker_started", job_timeout_sec=settings.structural_job_timeout_sec)
    watchdog_task = asyncio.create_task(_watchdog_loop())
    try:
        while True:
            try:
                processed = await process_structural_queue_once(
                    job_timeout_sec=settings.structural_job_timeout_sec
                )
                if not processed:
                    await asyncio.sleep(1)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("index.structural.worker_error", error=str(exc))
                await asyncio.sleep(2)
    finally:
        watchdog_task.cancel()
        try:
            await watchdog_task
        except asyncio.CancelledError:
            pass
