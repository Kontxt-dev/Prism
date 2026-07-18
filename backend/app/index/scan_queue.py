"""Redis-backed queue for GitHub clone/scan and local path scans (off API process)."""

from __future__ import annotations

import asyncio
import json
import os
import socket
from typing import Any
from uuid import UUID

from app.core.enums import IndexJobStatus, IndexJobType
from app.core.logging import get_logger
from app.db.session import async_session_factory
from app.infrastructure.redis_client import get_redis
from app.repositories.index_job_repository import IndexJobRepository

logger = get_logger(__name__)

SCAN_QUEUE = "index:scan:queue"
SCAN_DLQ = "index:scan:dlq"
SCAN_GROUP = "index:scan:group"
SCAN_CONSUMER_PREFIX = "index:scan:consumer"
SCAN_LOCK_PREFIX = "index:scan:lock"
MAX_RETRIES = 3
RETRY_DELAYS_SEC = (5, 30, 120)
LEASE_SECONDS = 7200
RECOVER_EVERY_IDLE_LOOPS = 30
RECOVER_IDLE_MS = 60_000


def _worker_id() -> str:
    return f"{socket.gethostname()}:{os.getpid()}"


def _consumer_name() -> str:
    return f"{SCAN_CONSUMER_PREFIX}:{_worker_id()}"


async def _ensure_scan_group() -> None:
    redis = get_redis()
    try:
        await redis.xgroup_create(SCAN_QUEUE, SCAN_GROUP, id="0-0", mkstream=True)
    except Exception as exc:
        if "BUSYGROUP" not in str(exc):
            raise


def _normalize_redis_value(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, bytes):
        return value.decode()
    return str(value)


def _lock_key(project_id: UUID, job_type: str) -> str:
    return f"{SCAN_LOCK_PREFIX}:{project_id}:{job_type}"


def _indexing_disabled() -> bool:
    return os.getenv("PRISM_DISABLE_BACKGROUND_SCAN") == "1"


async def enqueue_github_index(
    *,
    project_id: UUID,
    user_id: UUID,
    repo_full_name: str,
    branch: str,
    force: bool = False,
    target_sha: str | None = None,
) -> UUID | None:
    if _indexing_disabled():
        return None

    async with async_session_factory() as session:
        jobs = IndexJobRepository(session)
        job_type = IndexJobType.GITHUB_INDEX.value

        if not force:
            active = await jobs.get_active(project_id, job_type)
            if active is not None:
                await session.commit()
                logger.info(
                    "index.scan.deduped",
                    project_id=str(project_id),
                    job_id=str(active.id),
                    job_type=job_type,
                )
                return active.id
        else:
            await jobs.cancel_queued(project_id, job_type)

        payload = {
            "project_id": str(project_id),
            "user_id": str(user_id),
            "repo_full_name": repo_full_name,
            "branch": branch,
            "force": force,
            "target_sha": target_sha,
        }
        job = await jobs.create_job(
            project_id=project_id,
            job_type=job_type,
            payload=payload,
            target_sha=target_sha,
        )
        await session.commit()
        job_id = job.id

    redis = get_redis()
    await _ensure_scan_group()
    await redis.xadd(
        SCAN_QUEUE,
        {
            "payload": json.dumps(
                {
                    "job_id": str(job_id),
                    "job_type": IndexJobType.GITHUB_INDEX.value,
                    "project_id": str(project_id),
                    "user_id": str(user_id),
                    "repo_full_name": repo_full_name,
                    "branch": branch,
                    "force": force,
                    "target_sha": target_sha,
                    "retry_count": 0,
                }
            )
        },
    )
    logger.info(
        "index.scan.enqueued",
        project_id=str(project_id),
        job_id=str(job_id),
        job_type=IndexJobType.GITHUB_INDEX.value,
        force=force,
    )
    return job_id


async def enqueue_local_scan(
    *,
    project_id: UUID,
    root_path: str,
    force: bool = False,
) -> UUID | None:
    if _indexing_disabled():
        return None

    async with async_session_factory() as session:
        jobs = IndexJobRepository(session)
        job_type = IndexJobType.LOCAL_SCAN.value

        if not force:
            active = await jobs.get_active(project_id, job_type)
            if active is not None:
                await session.commit()
                logger.info(
                    "index.scan.deduped",
                    project_id=str(project_id),
                    job_id=str(active.id),
                    job_type=job_type,
                )
                return active.id
        else:
            await jobs.cancel_queued(project_id, job_type)

        payload = {
            "project_id": str(project_id),
            "root_path": root_path,
            "force": force,
        }
        job = await jobs.create_job(
            project_id=project_id,
            job_type=job_type,
            payload=payload,
        )
        await session.commit()
        job_id = job.id

    redis = get_redis()
    await _ensure_scan_group()
    await redis.xadd(
        SCAN_QUEUE,
        {
            "payload": json.dumps(
                {
                    "job_id": str(job_id),
                    "job_type": IndexJobType.LOCAL_SCAN.value,
                    "project_id": str(project_id),
                    "root_path": root_path,
                    "force": force,
                    "retry_count": 0,
                }
            )
        },
    )
    logger.info(
        "index.scan.enqueued",
        project_id=str(project_id),
        job_id=str(job_id),
        job_type=IndexJobType.LOCAL_SCAN.value,
        force=force,
    )
    return job_id


async def _acquire_project_lock(project_id: UUID, job_type: str) -> bool:
    redis = get_redis()
    acquired = await redis.set(
        _lock_key(project_id, job_type),
        _worker_id(),
        nx=True,
        ex=LEASE_SECONDS,
    )
    return bool(acquired)


async def _release_project_lock(project_id: UUID, job_type: str) -> None:
    redis = get_redis()
    key = _lock_key(project_id, job_type)
    owner = await redis.get(key)
    if owner is None:
        return
    if isinstance(owner, bytes):
        owner = owner.decode()
    if owner == _worker_id():
        await redis.delete(key)


async def _run_job(payload: dict[str, Any]) -> str:
    from app.tasks.github_tasks import run_github_index
    from app.tasks.index_tasks import run_initial_scan

    job_id = UUID(payload["job_id"])
    job_type = payload["job_type"]
    project_id = UUID(payload["project_id"])
    force = bool(payload.get("force"))

    async with async_session_factory() as session:
        jobs = IndexJobRepository(session)
        existing = await jobs.get_by_id(job_id)
        if existing is None:
            logger.info("index.scan.job_missing", job_id=str(job_id))
            return
        if existing.status == IndexJobStatus.CANCELLED.value:
            logger.info("index.scan.job_cancelled", job_id=str(job_id))
            return
        if existing.status in (
            IndexJobStatus.COMPLETED.value,
            IndexJobStatus.FAILED.value,
            IndexJobStatus.SKIPPED.value,
        ):
            logger.info("index.scan.job_already_done", job_id=str(job_id), status=existing.status)
            return
        claimed = await jobs.claim_running(
            job_id, lease_owner=_worker_id(), lease_seconds=LEASE_SECONDS
        )
        await session.commit()
        if claimed is None:
            logger.info("index.scan.job_not_claimable", job_id=str(job_id))
            return

    if not await _acquire_project_lock(project_id, job_type):
        # Another worker holds the project lock — put back as queued.
        async with async_session_factory() as session:
            jobs = IndexJobRepository(session)
            job = await jobs.get_by_id(job_id)
            if job and job.status == IndexJobStatus.RUNNING.value:
                job.status = IndexJobStatus.QUEUED.value
                job.lease_owner = None
                job.lease_until = None
                await session.commit()
        await asyncio.sleep(2)
        redis = get_redis()
        await redis.xadd(SCAN_QUEUE, {"payload": json.dumps(payload)})
        logger.info(
            "index.scan.lock_busy_requeue",
            project_id=str(project_id),
            job_id=str(job_id),
        )
        return "requeued"

    outcome = "failed"
    try:
        if job_type == IndexJobType.GITHUB_INDEX.value:
            outcome = await run_github_index(
                UUID(payload["project_id"]),
                UUID(payload["user_id"]),
                payload["repo_full_name"],
                payload["branch"],
                force=force,
                job_id=job_id,
                expected_sha=payload.get("target_sha"),
            )
        elif job_type == IndexJobType.LOCAL_SCAN.value:
            outcome = await run_initial_scan(
                UUID(payload["project_id"]),
                payload["root_path"],
                job_id=job_id,
            )
        else:
            raise RuntimeError(f"Unknown scan job_type: {job_type}")

        async with async_session_factory() as session:
            jobs = IndexJobRepository(session)
            job = await jobs.get_by_id(job_id)
            if job and job.status == IndexJobStatus.RUNNING.value:
                if outcome == "completed":
                    await jobs.mark_completed(job_id)
                elif outcome in ("skipped", "cancelled"):
                    await jobs.mark_skipped(job_id, outcome)
                else:
                    await jobs.mark_failed(job_id, f"Scan ended with {outcome}")
            await session.commit()
    except Exception:
        raise
    finally:
        await _release_project_lock(project_id, job_type)
    return outcome


async def recover_stuck_scan_jobs() -> int:
    recovered = 0
    async with async_session_factory() as session:
        jobs = IndexJobRepository(session)
        expired = await jobs.list_expired_leases(limit=50)
        redis = get_redis()
        await _ensure_scan_group()
        for job in expired:
            await jobs.requeue_expired(job)
            payload: dict[str, Any]
            try:
                payload = json.loads(job.payload_json or "{}")
            except json.JSONDecodeError:
                payload = {}
            payload.update(
                {
                    "job_id": str(job.id),
                    "job_type": job.job_type,
                    "project_id": str(job.project_id),
                    "retry_count": int(payload.get("retry_count", 0)),
                }
            )
            await redis.xadd(SCAN_QUEUE, {"payload": json.dumps(payload)})
            recovered += 1
            logger.warning(
                "index.scan.lease_recovered",
                job_id=str(job.id),
                project_id=str(job.project_id),
            )
        await session.commit()
    return recovered


async def process_scan_queue_once() -> bool:
    redis = get_redis()
    await _ensure_scan_group()
    consumer = _consumer_name()
    item = await redis.xreadgroup(
        SCAN_GROUP,
        consumer,
        streams={SCAN_QUEUE: ">"},
        count=1,
        block=1000,
    )
    if not item:
        return False
    _, entries = item[0]
    message_id, fields = entries[0]
    payload_raw = _normalize_redis_value(fields.get("payload"))
    if not payload_raw:
        await redis.xack(SCAN_QUEUE, SCAN_GROUP, message_id)
        return True
    payload = json.loads(payload_raw)
    retry_count = int(payload.get("retry_count", 0))
    job_id = payload.get("job_id")

    try:
        outcome = await _run_job(payload)
        if outcome not in {"requeued"}:
            logger.info("index.scan.completed", job_id=job_id, job_type=payload.get("job_type"))
    except Exception as exc:
        logger.warning(
            "index.scan.failed",
            job_id=job_id,
            retry_count=retry_count,
            error=str(exc),
        )
        if retry_count < MAX_RETRIES:
            delay = RETRY_DELAYS_SEC[min(retry_count, len(RETRY_DELAYS_SEC) - 1)]
            await asyncio.sleep(delay)
            payload["retry_count"] = retry_count + 1
            await redis.xadd(SCAN_QUEUE, {"payload": json.dumps(payload)})
            logger.info("index.scan.requeued", job_id=job_id, retry_count=payload["retry_count"])
        else:
            payload["final_error"] = str(exc)[:2000]
            await redis.xadd(SCAN_DLQ, {"payload": json.dumps(payload)})
            if job_id:
                async with async_session_factory() as session:
                    jobs = IndexJobRepository(session)
                    await jobs.mark_failed(UUID(job_id), str(exc)[:2000])
                    await session.commit()
            logger.error("index.scan.dlq", job_id=job_id)
    await redis.xack(SCAN_QUEUE, SCAN_GROUP, message_id)
    return True


async def scan_worker_loop() -> None:
    logger.info("index.scan.worker_started")
    idle_loops = 0
    while True:
        try:
            processed = await process_scan_queue_once()
            if not processed:
                idle_loops += 1
                if idle_loops >= RECOVER_EVERY_IDLE_LOOPS:
                    await recover_stuck_scan_jobs()
                    await _recover_stuck_messages()
                    idle_loops = 0
                await asyncio.sleep(1)
            else:
                idle_loops = 0
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("index.scan.worker_error", error=str(exc))
            await asyncio.sleep(2)


async def _recover_stuck_messages() -> int:
    redis = get_redis()
    await _ensure_scan_group()
    consumer = _consumer_name()
    recovered = 0
    try:
        stream, entries, _ = await redis.xautoclaim(
            SCAN_QUEUE,
            SCAN_GROUP,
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
            await redis.xack(SCAN_QUEUE, SCAN_GROUP, message_id)
            continue
        await redis.xadd(SCAN_QUEUE, {"payload": payload_raw})
        await redis.xack(SCAN_QUEUE, SCAN_GROUP, message_id)
        recovered += 1
    if recovered:
        logger.warning("index.scan.recovered", count=recovered)
    return recovered


async def mark_job_skipped(job_id: UUID, reason: str) -> None:
    async with async_session_factory() as session:
        jobs = IndexJobRepository(session)
        await jobs.mark_skipped(job_id, reason)
        await session.commit()


async def mark_job_completed(job_id: UUID) -> None:
    async with async_session_factory() as session:
        jobs = IndexJobRepository(session)
        await jobs.mark_completed(job_id)
        await session.commit()


async def mark_job_failed(job_id: UUID, error: str) -> None:
    async with async_session_factory() as session:
        jobs = IndexJobRepository(session)
        await jobs.mark_failed(job_id, error)
        await session.commit()
