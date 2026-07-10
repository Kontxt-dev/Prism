from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.core.exceptions import DomainError
from app.core.logging import get_correlation_id, get_logger

logger = get_logger(__name__)

_STATUS_MAP: dict[str, int] = {
    "not_found": 404,
    "unauthorized": 401,
    "forbidden": 403,
    "conflict": 409,
    "validation_error": 422,
    "rate_limit_exceeded": 429,
    "domain_error": 400,
}


async def domain_error_handler(_request: Request, exc: DomainError) -> JSONResponse:
    status = _STATUS_MAP.get(exc.code, 400)
    logger.warning(
        "http.domain_error",
        error_code=exc.code,
        message=exc.message,
        status_code=status,
    )
    headers: dict[str, str] = {}
    retry_after = getattr(exc, "retry_after", None)
    if retry_after is not None:
        headers["Retry-After"] = str(retry_after)
    return JSONResponse(
        status_code=status,
        content={
            "error": exc.code,
            "message": exc.message,
            "correlation_id": get_correlation_id(),
        },
        headers=headers,
    )


async def unhandled_error_handler(_request: Request, exc: Exception) -> JSONResponse:
    logger.error("http.unhandled_error", exc_info=exc)
    return JSONResponse(
        status_code=500,
        content={
            "error": "internal_error",
            "message": "An unexpected error occurred",
            "correlation_id": get_correlation_id(),
        },
    )


def _sanitize_validation_details(value: object) -> object:
    if isinstance(value, dict):
        return {key: _sanitize_validation_details(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_sanitize_validation_details(item) for item in value]
    if isinstance(value, BaseException):
        return str(value)
    return value


async def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    errors = exc.errors()
    logger.warning(
        "http.validation_error",
        path=request.url.path,
        errors=errors[:5],
        error_count=len(errors),
    )
    return JSONResponse(
        status_code=422,
        content={
            "error": "validation_error",
            "message": "Request validation failed",
            "details": _sanitize_validation_details(errors),
            "correlation_id": get_correlation_id(),
        },
    )
