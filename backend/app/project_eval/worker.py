"""Dedicated eval-worker entrypoint."""

from __future__ import annotations

import asyncio
from pathlib import Path

from app.config import settings
from app.core.logging import configure_logging, get_logger
from app.db.session import close_db, init_db
from app.infrastructure.qdrant_client import close_vector_store, init_vector_store
from app.infrastructure.redis_client import close_redis, init_redis
from app.intelligence.dependencies import init_intelligence_store
from app.observability.usage_recorder import start_usage_recorder, stop_usage_recorder
from app.project_eval.queue import eval_worker_loop

logger = get_logger(__name__)


async def _run() -> None:
    configure_logging()
    await init_redis()
    await init_db()
    init_intelligence_store(Path(settings.intelligence_db_path))
    start_usage_recorder()
    init_vector_store()
    logger.info("project_eval.worker.process_started")
    try:
        await eval_worker_loop()
    finally:
        await stop_usage_recorder()
        close_vector_store()
        await close_redis()
        await close_db()


def main() -> None:
    asyncio.run(_run())


if __name__ == "__main__":
    main()
