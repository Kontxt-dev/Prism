"""Tracks live WebSocket connections from paired desktop Agents.

This is intentionally separate from ``AgentDeviceService.is_online()``, which
derives "online" from heartbeat staleness (last 90s) for its existing callers
(pairing UI, index-command delivery). A registry entry here means a socket is
open right now; it is removed synchronously on disconnect, so ``is_connected``
never lags the way heartbeat-derived staleness does.

The registry is a plain in-process dict. If the backend ever runs more than
one worker/replica, a device's socket lives on exactly one process — a chat
request served by a different process will not see it as connected and will
fall back to the index path. That fallback is always safe (never a hard
failure), so this is a known scaling limitation, not a correctness bug.
Multi-process routing (e.g. Redis pub/sub) is not implemented here.
"""

from __future__ import annotations

import asyncio
from typing import Any
from uuid import UUID

from starlette.websockets import WebSocket

from app.core.logging import get_logger

logger = get_logger(__name__)


class AgentConnection:
    def __init__(self, device_id: UUID, websocket: WebSocket) -> None:
        self.device_id = device_id
        self._ws = websocket
        self._send_lock = asyncio.Lock()
        self.pending: dict[str, asyncio.Future] = {}

    async def send_request(self, message: dict[str, Any]) -> None:
        async with self._send_lock:
            await self._ws.send_json(message)

    def resolve(self, request_id: str, payload: dict[str, Any]) -> None:
        future = self.pending.pop(request_id, None)
        if future is not None and not future.done():
            future.set_result(payload)

    def fail_all(self, exc: Exception) -> None:
        for future in self.pending.values():
            if not future.done():
                future.set_exception(exc)
        self.pending.clear()


class AgentConnectionRegistry:
    def __init__(self) -> None:
        self._connections: dict[UUID, AgentConnection] = {}

    def register(self, device_id: UUID, websocket: WebSocket) -> AgentConnection:
        conn = AgentConnection(device_id, websocket)
        self._connections[device_id] = conn
        logger.info("agent_ws.connected", device_id=str(device_id))
        return conn

    def unregister(self, device_id: UUID) -> None:
        if self._connections.pop(device_id, None) is not None:
            logger.info("agent_ws.disconnected", device_id=str(device_id))

    def get(self, device_id: UUID) -> AgentConnection | None:
        return self._connections.get(device_id)

    def is_connected(self, device_id: UUID) -> bool:
        return device_id in self._connections


_registry = AgentConnectionRegistry()


def get_agent_registry() -> AgentConnectionRegistry:
    return _registry
