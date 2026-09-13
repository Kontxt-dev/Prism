"""Redis stream queue for project eval jobs."""

from __future__ import annotations

import asyncio
import json
import os
import socket
from typing import Any
from uuid import UUID

from app.core.logging import get_logger
from app.db.session import async_session_factory
from app.infrastructure.redis_client import get_redis

logger = get_logger(__name__)

EVAL_QUEUE = "project_eval:queue"
EVAL_DLQ = "project_eval:dlq"
EVAL_GROUP = "project_eval:group"
EVAL_PENDING = "project_eval:pending"
MAX_RETRIES = 3
RETRY_DELAYS_SEC = (5, 30, 120)
RECOVER_IDLE_MS = 60_000
RECOVER_EVERY_IDLE_LOOPS = 30


def _consumer_name() -> str:
    return f"project_eval:consumer:{socket.gethostname()}:{os.getpid()}"


def _normalize_redis_value(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, bytes):
        return value.decode()
    return str(value)


async def _ensure_group() -> None:
    redis = get_redis()
    try:
        await redis.xgroup_create(EVAL_QUEUE, EVAL_GROUP, id="0-0", mkstream=True)
    except Exception as exc:
        if "BUSYGROUP" not in str(exc):
            raise


async def enqueue_run(run_id: UUID, retry_count: int = 0) -> None:
    redis = get_redis()
    payload = json.dumps({"run_id": str(run_id), "retry_count": retry_count})
    message_id = await redis.xadd(EVAL_QUEUE, {"payload": payload})
    await redis.sadd(EVAL_PENDING, str(run_id))
    logger.info("project_eval.enqueued", run_id=str(run_id), message_id=message_id)


async def dlq_length() -> int:
    redis = get_redis()
    try:
        return int(await redis.xlen(EVAL_DLQ) or 0)
    except Exception:
        return 0


async def _run_job(payload: dict[str, Any]) -> None:
    from app.project_eval.coordinator import execute_run

    run_id = UUID(str(payload["run_id"]))
    async with async_session_factory() as session:
        await execute_run(session, run_id)
        await session.commit()


async def process_eval_queue_once() -> bool:
    redis = get_redis()
    await _ensure_group()
    consumer = _consumer_name()
    item = await redis.xreadgroup(
        EVAL_GROUP,
        consumer,
        streams={EVAL_QUEUE: ">"},
        count=1,
        block=1000,
    )
    if not item:
        return False
    _, entries = item[0]
    message_id, fields = entries[0]
    payload_raw = _normalize_redis_value(fields.get("payload"))
    if not payload_raw:
        await redis.xack(EVAL_QUEUE, EVAL_GROUP, message_id)
        return True
    payload = json.loads(payload_raw)
    retry_count = int(payload.get("retry_count", 0))
    run_id = payload.get("run_id")
    try:
        await _run_job(payload)
        if run_id:
            await redis.srem(EVAL_PENDING, str(run_id))
        logger.info("project_eval.completed", run_id=run_id)
    except Exception as exc:
        logger.warning(
            "project_eval.failed",
            run_id=run_id,
            retry_count=retry_count,
            error=str(exc),
        )
        if retry_count < MAX_RETRIES:
            delay = RETRY_DELAYS_SEC[min(retry_count, len(RETRY_DELAYS_SEC) - 1)]
            await asyncio.sleep(delay)
            payload["retry_count"] = retry_count + 1
            await redis.xadd(EVAL_QUEUE, {"payload": json.dumps(payload)})
        else:
            payload["final_error"] = str(exc)[:2000]
            await redis.xadd(EVAL_DLQ, {"payload": json.dumps(payload)})
            logger.error("project_eval.dlq", run_id=run_id)
            if run_id:
                await redis.srem(EVAL_PENDING, str(run_id))
                try:
                    from app.db.models.project_eval import ProjectEvalRun

                    async with async_session_factory() as session:
                        run = await session.get(ProjectEvalRun, UUID(str(run_id)))
                        if run is not None and run.status not in {"completed", "cancelled"}:
                            run.status = "failed"
                            run.error_text = str(exc)[:2000]
                            await session.commit()
                except Exception as db_exc:
                    logger.warning("project_eval.dlq_mark_failed", error=str(db_exc))
    await redis.xack(EVAL_QUEUE, EVAL_GROUP, message_id)
    return True


async def _recover_stuck_messages() -> int:
    redis = get_redis()
    await _ensure_group()
    consumer = _consumer_name()
    recovered = 0
    try:
        _stream, entries, _ = await redis.xautoclaim(
            EVAL_QUEUE,
            EVAL_GROUP,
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
            await redis.xack(EVAL_QUEUE, EVAL_GROUP, message_id)
            continue
        await redis.xadd(EVAL_QUEUE, {"payload": payload_raw})
        await redis.xack(EVAL_QUEUE, EVAL_GROUP, message_id)
        recovered += 1
    return recovered


async def eval_worker_loop() -> None:
    logger.info("project_eval.worker_started")
    idle_loops = 0
    while True:
        try:
            processed = await process_eval_queue_once()
            if not processed:
                idle_loops += 1
                if idle_loops >= RECOVER_EVERY_IDLE_LOOPS:
                    await _recover_stuck_messages()
                    idle_loops = 0
                await asyncio.sleep(1)
            else:
                idle_loops = 0
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("project_eval.worker_error", error=str(exc))
            await asyncio.sleep(2)
