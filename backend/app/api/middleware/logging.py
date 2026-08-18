import time

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.logging import get_logger

logger = get_logger(__name__)


class RequestLoggingMiddleware:
    """Pure ASGI middleware — BaseHTTPMiddleware buffers streaming responses
    through an internal channel, which breaks SSE chunk-by-chunk delivery."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        start = time.perf_counter()
        method = scope.get("method")
        path = scope.get("path")
        query = scope.get("query_string", b"").decode() or None
        logger.info("http.request.started", method=method, path=path, query=query)

        status_holder: dict[str, int] = {}

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                status_holder["status_code"] = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        except Exception:
            duration_ms = round((time.perf_counter() - start) * 1000, 2)
            logger.error(
                "http.request.failed",
                method=method,
                path=path,
                duration_ms=duration_ms,
                exc_info=True,
            )
            raise

        duration_ms = round((time.perf_counter() - start) * 1000, 2)
        logger.info(
            "http.request.completed",
            method=method,
            path=path,
            status_code=status_holder.get("status_code"),
            duration_ms=duration_ms,
        )
