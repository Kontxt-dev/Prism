import logging
import sys
from contextvars import ContextVar
from typing import Any

import structlog

from app.config import settings

_correlation_id: ContextVar[str | None] = ContextVar("correlation_id", default=None)
_bound_context: ContextVar[dict[str, Any]] = ContextVar("bound_context", default={})


def configure_logging() -> None:
    shared_processors: list[Any] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.processors.StackInfoRenderer(),
    ]

    if settings.log_json:
        renderer: Any = structlog.processors.JSONRenderer()
    else:
        renderer = structlog.dev.ConsoleRenderer()

    structlog.configure(
        processors=[
            *shared_processors,
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )

    formatter = structlog.stdlib.ProcessorFormatter(
        processors=[
            structlog.stdlib.ProcessorFormatter.remove_processors_meta,
            renderer,
        ],
    )

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(formatter)

    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(settings.log_level.upper())

    for name in ("uvicorn", "uvicorn.access"):
        logging.getLogger(name).setLevel(settings.log_level.upper())

    sql_level = logging.INFO if settings.db_echo else logging.WARNING
    for name in ("sqlalchemy.engine", "sqlalchemy.pool", "sqlalchemy.dialects", "sqlalchemy.orm"):
        logging.getLogger(name).setLevel(sql_level)


def get_logger(name: str) -> structlog.stdlib.BoundLogger:
    return structlog.get_logger(name)


def set_correlation_id(correlation_id: str) -> None:
    _correlation_id.set(correlation_id)
    structlog.contextvars.bind_contextvars(correlation_id=correlation_id)


def get_correlation_id() -> str | None:
    return _correlation_id.get()


def bind_context(**kwargs: Any) -> None:
    clean = {k: v for k, v in kwargs.items() if v is not None}
    current = dict(_bound_context.get())
    current.update(clean)
    _bound_context.set(current)
    structlog.contextvars.bind_contextvars(**clean)


def clear_context() -> None:
    _bound_context.set({})
    structlog.contextvars.clear_contextvars()
