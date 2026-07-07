from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.exception_handlers import domain_error_handler, unhandled_error_handler
from app.api.middleware.correlation import CorrelationIdMiddleware
from app.api.middleware.logging import RequestLoggingMiddleware
from app.api.router import api_router, mcp_standalone
from app.config import settings
from app.core.exceptions import DomainError
from app.core.logging import configure_logging, get_logger
from app.db.session import async_session_factory, close_db, init_db
from app.indexer.service import init_indexer
from app.infrastructure.redis_client import close_redis, init_redis
from app.services.rate_limit_service import init_rate_limit_service, refresh_rate_limit_policies
from app.services.session_service import init_session_service

logger = get_logger(__name__)


@asynccontextmanager
async def test_lifespan(app: FastAPI):
    configure_logging()
    yield


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging()
    await init_redis()
    await init_db()
    init_indexer(async_session_factory)

    # Initialize Qdrant collection (non-fatal if Qdrant is down)
    from app.indexer.init_qdrant import ensure_collection
    await ensure_collection()

    logger.info("app.started", version=settings.app_version, debug=settings.debug)
    yield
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
        description="Prompt orchestration API — plans, scopes, and optimizes prompts.",
        lifespan=test_lifespan if testing else lifespan,
    )

    app.add_middleware(RequestLoggingMiddleware)
    app.add_middleware(CorrelationIdMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[settings.frontend_url, "http://localhost:3000"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.add_exception_handler(DomainError, domain_error_handler)
    app.add_exception_handler(Exception, unhandled_error_handler)

    app.include_router(api_router)
    app.include_router(mcp_standalone)
    return app


app = create_app()
