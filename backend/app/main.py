from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlparse

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware

from app.api.exception_handlers import (
    domain_error_handler,
    unhandled_error_handler,
    validation_error_handler,
)
from app.api.middleware.correlation import CorrelationIdMiddleware
from app.api.middleware.logging import RequestLoggingMiddleware
from app.api.router import api_router
from app.config import settings
from app.core.exceptions import DomainError
from app.core.logging import configure_logging, get_logger
from app.db.session import close_db, init_db
from app.index.enrichment_queue import start_enrichment_worker, stop_enrichment_worker
from app.infrastructure.qdrant_client import (
    close_chat_memory_vector_store,
    close_connector_vector_store,
    close_vector_store,
    init_chat_memory_vector_store,
    init_connector_vector_store,
    init_vector_store,
)
from app.infrastructure.redis_client import close_redis, init_redis
from app.intelligence.dependencies import init_intelligence_store
from app.observability.usage_recorder import start_usage_recorder, stop_usage_recorder
from app.services.rate_limit_service import (
    init_rate_limit_service,
    refresh_rate_limit_policies,
)
from app.services.session_service import init_session_service

logger = get_logger(__name__)


def _cors_origins() -> list[str]:
    origins: set[str] = {
        settings.frontend_url,
        "http://localhost:3000",
        "http://localhost:3002",
        "http://127.0.0.1:3000",
        "http://127.0.0.1:3002",
        "http://localhost:3001",
        "http://127.0.0.1:3001",
    }
    parsed = urlparse(settings.frontend_url)
    if parsed.scheme and parsed.hostname and parsed.port:
        port = parsed.port
        origins.add(f"{parsed.scheme}://{parsed.hostname}:{port}")
        origins.add(f"http://localhost:{port}")
        origins.add(f"http://127.0.0.1:{port}")
    return sorted(o for o in origins if o)


@asynccontextmanager
async def test_lifespan(app: FastAPI):
    configure_logging()
    await init_redis()
    init_intelligence_store(Path(settings.intelligence_db_path))
    yield
    await close_redis()


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging()
    await init_redis()
    await init_db()
    init_intelligence_store(Path(settings.intelligence_db_path))
    init_vector_store()
    init_chat_memory_vector_store()
    init_connector_vector_store()
    start_usage_recorder()
    from app.work.queue_worker import start_work_sync_worker
    from app.work.reconcile import start_reconcile_worker

    start_work_sync_worker()
    start_reconcile_worker()
    from app.project_eval.rpc_bridge import start_eval_rpc_subscriber

    if settings.project_eval_enabled:
        start_eval_rpc_subscriber()
    if settings.run_enrichment_worker:
        start_enrichment_worker()
    logger.info("app.started", version=settings.app_version, debug=settings.debug)
    yield
    from app.work.queue_worker import stop_work_sync_worker
    from app.work.reconcile import stop_reconcile_worker

    await stop_work_sync_worker()
    await stop_reconcile_worker()
    from app.project_eval.rpc_bridge import stop_eval_rpc_subscriber

    await stop_eval_rpc_subscriber()
    if settings.run_enrichment_worker:
        await stop_enrichment_worker()
    await stop_usage_recorder()
    close_vector_store()
    close_chat_memory_vector_store()
    close_connector_vector_store()
    await close_db()
    await close_redis()
    logger.info("app.stopped")


def create_app(*, testing: bool = False, rate_limit_enabled: bool | None = None) -> FastAPI:
    enabled = settings.rate_limit_enabled if rate_limit_enabled is None else rate_limit_enabled
    if testing and rate_limit_enabled is None:
        enabled = False

    refresh_rate_limit_policies()
    init_rate_limit_service(testing=testing, enabled=enabled)
    init_session_service(testing=testing)

    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        description="Prism API — authentication, codebase intelligence, and orchestration.",
        lifespan=test_lifespan if testing else lifespan,
    )

    app.add_middleware(RequestLoggingMiddleware)
    app.add_middleware(CorrelationIdMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_cors_origins(),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.add_exception_handler(DomainError, domain_error_handler)
    app.add_exception_handler(Exception, unhandled_error_handler)
    app.add_exception_handler(RequestValidationError, validation_error_handler)

    app.include_router(api_router)

    # Root probes for orchestrators / docker healthchecks (also under /api/v1).
    from app.api.routes.health import health_check, readiness_check

    app.add_api_route("/health", health_check, methods=["GET"])
    app.add_api_route("/ready", readiness_check, methods=["GET"])
    return app


app = create_app()
