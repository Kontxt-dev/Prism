"""Request/response RPC over a connected desktop Agent's WebSocket."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any
from uuid import UUID

from app.config import settings
from app.services.agent_connection_registry import get_agent_registry


class AgentRpcError(Exception):
    """Base class for a failed agent RPC round trip."""


class AgentOfflineError(AgentRpcError):
    """No connected socket exists for this device."""


class AgentRpcTimeoutError(AgentRpcError):
    """The agent did not reply within the timeout."""


class AgentRpcClient:
    async def request(
        self,
        device_id: UUID,
        type: str,  # noqa: A002 - matches the wire message field name
        params: dict[str, Any],
        timeout: float | None = None,
    ) -> dict[str, Any]:
        conn = get_agent_registry().get(device_id)
        if conn is None:
            raise AgentOfflineError(f"No connected agent for device {device_id}")

        request_id = uuid.uuid4().hex
        future: asyncio.Future = asyncio.get_event_loop().create_future()
        conn.pending[request_id] = future
        try:
            await conn.send_request({"id": request_id, "type": type, "params": params})
        except Exception as exc:
            conn.pending.pop(request_id, None)
            raise AgentOfflineError(str(exc)) from exc

        try:
            reply = await asyncio.wait_for(
                future, timeout=timeout or settings.agent_rpc_timeout_sec
            )
        except TimeoutError as exc:
            conn.pending.pop(request_id, None)
            raise AgentRpcTimeoutError(
                f"Agent did not respond to '{type}' within timeout"
            ) from exc

        if not reply.get("ok", False):
            raise AgentRpcError(str(reply.get("error") or "Agent RPC failed"))
        return reply.get("data") or {}
