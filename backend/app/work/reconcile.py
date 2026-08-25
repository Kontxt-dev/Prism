from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

from app.core.logging import get_logger
from app.db.session import async_session_factory
from app.repositories.work_repository import ProjectBindingRepository
from app.work.binding_service import BindingService
from app.work.adapters.jira.service import JiraService
from app.work.adapters.notion.service import NotionService
from app.work.adapters.slack.service import SlackService
from app.repositories.oauth_connection_repository import OAuthConnectionRepository
from app.repositories.project_repository import ProjectRepository
from app.repositories.work_repository import SyncJobRepository

logger = get_logger(__name__)

RECONCILE_INTERVAL_SEC = 3600


async def reconcile_stale_bindings_once(stale_minutes: int = 30) -> int:
    cutoff = datetime.now(UTC) - timedelta(minutes=stale_minutes)
    enqueued = 0
    async with async_session_factory() as session:
        bindings_repo = ProjectBindingRepository(session)
        binding_service = BindingService(
            session,
            binding_repo=bindings_repo,
            project_repo=ProjectRepository(session),
            jira_service=JiraService(OAuthConnectionRepository(session)),
            notion_service=NotionService(OAuthConnectionRepository(session)),
            slack_service=SlackService(OAuthConnectionRepository(session)),
            linear_service=__import__(
                "app.work.adapters.linear.service", fromlist=["LinearService"]
            ).LinearService(OAuthConnectionRepository(session)),
            sync_jobs=SyncJobRepository(session),
        )
        from sqlalchemy import select
        from app.db.models.project_binding import ProjectBinding

        stmt = select(ProjectBinding).where(
            ProjectBinding.is_active.is_(True),
        )
        result = await session.execute(stmt)
        bindings = list(result.scalars().all())
        for binding in bindings:
            if binding.last_synced_at is None or binding.last_synced_at < cutoff:
                await binding_service.enqueue_sync(binding.id, cold=False)
                enqueued += 1
        await session.commit()
    if enqueued:
        logger.info("work.reconcile.enqueued", count=enqueued)
    return enqueued


async def reconcile_loop() -> None:
    while True:
        try:
            await reconcile_stale_bindings_once()
            await asyncio.sleep(RECONCILE_INTERVAL_SEC)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("work.reconcile.error", error=str(exc))
            await asyncio.sleep(60)


_reconcile_task: asyncio.Task | None = None


def start_reconcile_worker() -> None:
    global _reconcile_task
    if _reconcile_task is None or _reconcile_task.done():
        _reconcile_task = asyncio.create_task(reconcile_loop())


async def stop_reconcile_worker() -> None:
    global _reconcile_task
    if _reconcile_task is not None:
        _reconcile_task.cancel()
        try:
            await _reconcile_task
        except asyncio.CancelledError:
            pass
        _reconcile_task = None
