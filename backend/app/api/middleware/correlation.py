import uuid

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.logging import set_correlation_id


class CorrelationIdMiddleware:
    """Pure ASGI middleware — BaseHTTPMiddleware buffers streaming responses
    through an internal channel, which breaks SSE chunk-by-chunk delivery."""

    HEADER = "X-Correlation-ID"

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = dict(scope.get("headers") or [])
        correlation_id = (
            headers.get(self.HEADER.lower().encode(), b"").decode() or str(uuid.uuid4())
        )
        set_correlation_id(correlation_id)

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                message_headers = list(message.get("headers") or [])
                message_headers.append((self.HEADER.encode(), correlation_id.encode()))
                message["headers"] = message_headers
            await send(message)

        await self.app(scope, receive, send_wrapper)
