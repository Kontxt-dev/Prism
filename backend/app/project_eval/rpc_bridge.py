"""Redis PUBLISH bridge: eval-worker → API replica that holds the agent WS."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from typing import Any
from uuid import UUID

from app.config import settings
from app.core.logging import get_logger
from app.infrastructure.redis_client import get_redis
from app.services.agent_rpc_client import AgentOfflineError, AgentRpcClient, AgentRpcError, AgentRpcTimeoutError

logger = get_logger(__name__)

RPC_CHANNEL = "project_eval:rpc"
REPLY_PREFIX = "project_eval:rpc_res:"
REPLY_LIST_PREFIX = "project_eval:rpc_wait:"


def reply_key(request_id: str) -> str:
    return f"{REPLY_PREFIX}{request_id}"


def wait_key(request_id: str) -> str:
    return f"{REPLY_LIST_PREFIX}{request_id}"


def resolve_rpc_timeout(payload: dict[str, Any], fallback: float) -> float:
    """BRPOP / AgentRpcClient wait. Prefer payload timeout_sec (already +30 from coordinator)."""
    raw = payload.get("timeout_sec")
    if raw is not None:
        try:
            return float(raw)
        except (TypeError, ValueError):
            return float(fallback)
    params = payload.get("params")
    if isinstance(params, dict) and params.get("timeout_sec") is not None:
        try:
            return float(params["timeout_sec"]) + 30.0
        except (TypeError, ValueError):
            return float(fallback)
    return float(fallback)


def reply_ttl_sec(wait_sec: float) -> int:
    """Reply must outlive BRPOP. Mutation wait is 210s; a 120s TTL would drop it."""
    return max(120, int(wait_sec) + 30)


async def worker_call(
    *,
    device_id: UUID,
    rpc_type: str,
    params: dict[str, Any],
    timeout: float | None = None,
) -> dict[str, Any]:
    """PUBLISH a request; BRPOP the reply list. Times out if no API subscriber."""
    redis = get_redis()
    request_id = uuid.uuid4().hex
    wait_sec = float(timeout if timeout is not None else settings.agent_eval_rpc_timeout_sec)
    payload = {
        "request_id": request_id,
        "device_id": str(device_id),
        "type": rpc_type,
        "params": params,
        "timeout_sec": wait_sec,
        "reply_key": reply_key(request_id),
        "wait_key": wait_key(request_id),
    }
    await redis.publish(RPC_CHANNEL, json.dumps(payload))
    end_time = time.monotonic() + wait_sec
    item = None
    while time.monotonic() < end_time:
        chunk = min(5, max(1, int(end_time - time.monotonic())))
        try:
            item = await redis.brpop(wait_key(request_id), timeout=chunk)
            if item:
                break
        except Exception as exc:
            if "Timeout reading from redis" in str(exc) or "TimeoutError" in type(exc).__name__:
                continue
            raise
    if not item:
        raise TimeoutError(f"eval rpc timeout: {rpc_type}")
    _, raw = item
    data = json.loads(raw)
    if not data.get("ok"):
        error = str(data.get("error") or "rpc failed")
        if data.get("offline"):
            raise AgentOfflineError(error)
        raise AgentRpcError(error)
    result = data.get("data") or {}
    return result if isinstance(result, dict) else {"value": result}


_device_locks: dict[str, asyncio.Lock] = {}
_device_locks_guard = asyncio.Lock()


async def _lock_for_device(device_id: str) -> asyncio.Lock:
    async with _device_locks_guard:
        lock = _device_locks.get(device_id)
        if lock is None:
            lock = asyncio.Lock()
            _device_locks[device_id] = lock
        return lock


async def handle_published_request(payload: dict[str, Any]) -> None:
    """API-side: if this process holds the WS, perform the RPC and SET/LPUSH reply."""
    device_id = UUID(str(payload["device_id"]))
    wait = str(payload.get("wait_key") or wait_key(str(payload["request_id"])))
    reply = str(payload.get("reply_key") or reply_key(str(payload["request_id"])))
    redis = get_redis()
    timeout = resolve_rpc_timeout(payload, settings.agent_eval_rpc_timeout_sec)
    ttl = reply_ttl_sec(timeout)
    lock = await _lock_for_device(str(device_id))
    body: dict[str, Any] | None = None
    async with lock:
        try:
            data = await AgentRpcClient().request(
                device_id,
                str(payload["type"]),
                payload.get("params") or {},
                timeout=timeout,
            )
            body = {"ok": True, "data": data}
        except AgentOfflineError as exc:
            # Another replica may own the socket — stay silent so they can answer.
            logger.info("project_eval.rpc.offline_here", device_id=str(device_id), error=str(exc))
            return
        except AgentRpcTimeoutError as exc:
            body = {"ok": False, "error": str(exc)}
        except AgentRpcError as exc:
            body = {"ok": False, "error": str(exc)}
        except Exception as exc:
            body = {"ok": False, "error": str(exc)[:500]}
    if body is None:
        return
    encoded = json.dumps(body)
    await redis.set(reply, encoded, ex=ttl)
    await redis.lpush(wait, encoded)
    await redis.expire(wait, ttl)


_subscriber_task: asyncio.Task | None = None


async def _dispatch_published_request(payload: dict[str, Any]) -> None:
    try:
        await handle_published_request(payload)
    except Exception as exc:
        logger.warning("project_eval.rpc.dispatch_error", error=str(exc))


async def _subscriber_loop() -> None:
    redis = get_redis()
    pubsub = redis.pubsub()
    await pubsub.subscribe(RPC_CHANNEL)
    logger.info("project_eval.rpc.subscriber_started")
    try:
        async for message in pubsub.listen():
            if message is None:
                continue
            if message.get("type") != "message":
                continue
            raw = message.get("data")
            if not raw:
                continue
            try:
                payload = json.loads(raw)
            except Exception as exc:
                logger.warning("project_eval.rpc.subscriber_error", error=str(exc))
                continue
            asyncio.create_task(_dispatch_published_request(payload))
    finally:
        await pubsub.unsubscribe(RPC_CHANNEL)
        await pubsub.aclose()


def start_eval_rpc_subscriber() -> None:
    global _subscriber_task
    if _subscriber_task is not None and not _subscriber_task.done():
        return
    _subscriber_task = asyncio.create_task(_subscriber_loop())


async def stop_eval_rpc_subscriber() -> None:
    global _subscriber_task
    if _subscriber_task is None:
        return
    _subscriber_task.cancel()
    try:
        await _subscriber_task
    except asyncio.CancelledError:
        pass
    _subscriber_task = None
