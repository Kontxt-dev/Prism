from __future__ import annotations

import asyncio
import json
from uuid import UUID

from app.core.logging import get_logger
from app.db.session import async_session_factory
from app.infrastructure.redis_client import get_redis
from app.repositories.oauth_connection_repository import OAuthConnectionRepository
from app.repositories.project_repository import ProjectRepository
from app.repositories.work_repository import ProjectBindingRepository, SyncJobRepository
from app.work.adapters.elasticsearch.service import ElasticsearchService
from app.work.adapters.jira.service import JiraService
from app.work.adapters.notion.service import NotionService
from app.work.adapters.splunk.service import SplunkService
from app.work.binding_service import WORK_SYNC_QUEUE, BindingService

logger = get_logger(__name__)

WORK_SYNC_DLQ = "work:sync:dlq"
MAX_RETRIES = 3
RETRY_DELAYS_SEC = (5, 30, 120)


async def process_work_sync_queue_once() -> bool:
    redis = get_redis()
    item = await redis.blpop(WORK_SYNC_QUEUE, timeout=1)
    if not item:
        return False

    _, payload_raw = item
    payload = json.loads(payload_raw)
    binding_id = UUID(payload["binding_id"])
    job_id = UUID(payload["job_id"])
    cold = bool(payload.get("cold"))
    retry_count = int(payload.get("retry_count", 0))

    async with async_session_factory() as session:
        binding_service = BindingService(
            session,
            binding_repo=ProjectBindingRepository(session),
            project_repo=ProjectRepository(session),
            jira_service=JiraService(OAuthConnectionRepository(session)),
            notion_service=NotionService(OAuthConnectionRepository(session)),
            linear_service=__import__(
                "app.work.adapters.linear.service", fromlist=["LinearService"]
            ).LinearService(OAuthConnectionRepository(session)),
            elasticsearch_service=ElasticsearchService(OAuthConnectionRepository(session)),
            splunk_service=SplunkService(OAuthConnectionRepository(session)),
            sync_jobs=SyncJobRepository(session),
        )
        try:
            await binding_service.run_sync_job(binding_id, job_id, cold=cold)
            await session.commit()
            logger.info("work.sync.completed", binding_id=str(binding_id), job_id=str(job_id))
        except Exception as exc:
            await session.commit()
            logger.warning(
                "work.sync.failed",
                binding_id=str(binding_id),
                job_id=str(job_id),
                retry_count=retry_count,
                error=str(exc),
            )
            if retry_count < MAX_RETRIES:
                delay = RETRY_DELAYS_SEC[min(retry_count, len(RETRY_DELAYS_SEC) - 1)]
                await asyncio.sleep(delay)
                payload["retry_count"] = retry_count + 1
                await redis.rpush(WORK_SYNC_QUEUE, json.dumps(payload))
                logger.info(
                    "work.sync.requeued",
                    binding_id=str(binding_id),
                    retry_count=retry_count + 1,
                )
            else:
                payload["final_error"] = str(exc)[:2000]
                await redis.rpush(WORK_SYNC_DLQ, json.dumps(payload))
                logger.error("work.sync.dlq", binding_id=str(binding_id), job_id=str(job_id))
    return True


async def work_sync_worker_loop() -> None:
    logger.info("work.sync.worker_started")
    while True:
        try:
            processed = await process_work_sync_queue_once()
            if not processed:
                await asyncio.sleep(1)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("work.sync.worker_error", error=str(exc))
            await asyncio.sleep(2)


_worker_task: asyncio.Task | None = None


def start_work_sync_worker() -> None:
    global _worker_task
    if _worker_task is None or _worker_task.done():
        _worker_task = asyncio.create_task(work_sync_worker_loop())


async def stop_work_sync_worker() -> None:
    global _worker_task
    if _worker_task is not None:
        _worker_task.cancel()
        try:
            await _worker_task
        except asyncio.CancelledError:
            pass
        _worker_task = None
