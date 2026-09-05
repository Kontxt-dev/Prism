"""Dedicated structural + scan ingest worker entrypoint (docker ingest-worker service)."""

from __future__ import annotations

import asyncio
from pathlib import Path

from app.config import settings
from app.core.logging import configure_logging, get_logger
from app.db.session import close_db, init_db
from app.index.scan_queue import scan_worker_loop
from app.index.structural_queue import structural_worker_loop
from app.infrastructure.qdrant_client import close_vector_store, init_vector_store
from app.infrastructure.redis_client import close_redis, init_redis
from app.intelligence.dependencies import init_intelligence_store
from app.observability.usage_recorder import start_usage_recorder, stop_usage_recorder

logger = get_logger(__name__)


async def _run() -> None:
    configure_logging()
    await init_redis()
    await init_db()
    init_intelligence_store(Path(settings.intelligence_db_path))
    start_usage_recorder()
    init_vector_store()
    logger.info("index.ingest.worker_started")
    try:
        await asyncio.gather(
            structural_worker_loop(),
            scan_worker_loop(),
        )
    finally:
        await stop_usage_recorder()
        close_vector_store()
        await close_redis()
        await close_db()


def main() -> None:
    asyncio.run(_run())


if __name__ == "__main__":
    main()
