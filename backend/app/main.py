from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.exception_handlers import domain_error_handler, unhandled_error_handler
from app.api.middleware.correlation import CorrelationIdMiddleware
from app.api.middleware.logging import RequestLoggingMiddleware
from app.api.router import api_router
from app.config import settings
from app.core.exceptions import DomainError
from app.core.logging import configure_logging, get_logger
from app.db.session import close_db, init_db

logger = get_logger(__name__)


@asynccontextmanager
async def test_lifespan(app: FastAPI):
    configure_logging()
    yield


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging()
    await init_db()
    logger.info("app.started", version=settings.app_version, debug=settings.debug)
    yield
    await close_db()
    logger.info("app.stopped")


def create_app(*, testing: bool = False) -> FastAPI:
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
    return app


app = create_app()
