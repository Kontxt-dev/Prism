"""Buffered writer for Vertex token-usage rows.

Metering must never add latency to an LLM call, so ``record()`` is synchronous,
non-blocking, and lossy under pressure: it drops onto a bounded queue that a
background task drains into Postgres in batches.  A hard crash loses at most one
flush window (default 2s) of usage — acceptable for cost attribution, and the
dropped/flush counters make the loss visible rather than silent.

Every process that talks to Vertex runs its own recorder: the API server plus
each ``index-worker`` / ``structural-worker`` replica.
"""

from __future__ import annotations

import asyncio
import uuid
from collections import defaultdict
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.config import settings
from app.core.logging import get_logger
from app.db.models.llm_usage import NIL_UUID, LlmUsageDaily, LlmUsageEvent
from app.enterprise.ops import get_metrics_registry

logger = get_logger(__name__)

_ROLLUP_KEYS = (
    "day",
    "user_id",
    "org_id",
    "project_id",
    "operation",
    "model_version",
    "traffic_type",
)
_ROLLUP_SUMS = (
    "requests",
    "errors",
    "prompt_tokens",
    "cached_prompt_tokens",
    "output_tokens",
    "thoughts_tokens",
    "tool_prompt_tokens",
    "total_tokens",
    "latency_ms_sum",
)
_TOKEN_FIELDS = (
    "prompt_tokens",
    "cached_prompt_tokens",
    "output_tokens",
    "thoughts_tokens",
    "tool_prompt_tokens",
    "total_tokens",
)


def _as_uuid(value: Any) -> uuid.UUID | None:
    if value is None:
        return None
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (ValueError, AttributeError, TypeError):
        return None


def _trim(value: Any, length: int) -> str | None:
    if value is None:
        return None
    rendered = str(value)
    return rendered[:length] if rendered else None


class UsageRecorder:
    def __init__(self, *, max_queue: int = 10_000) -> None:
        self._queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=max_queue)
        self._task: asyncio.Task[None] | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._dropped = 0
        self._written = 0
        self._flush_failures = 0

    # -- lifecycle ---------------------------------------------------

    def start(self) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        if self._task is not None and not self._task.done() and self._loop is loop:
            return
        self._loop = loop
        self._task = loop.create_task(self._run(), name="llm-usage-recorder")
        logger.info("llm.usage.recorder_started")

    async def stop(self) -> None:
        task = self._task
        self._task = None
        if task is not None:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception as exc:
                logger.warning("llm.usage.recorder_stop_error", error=str(exc))
        await self._drain_once(final=True)
        logger.info(
            "llm.usage.recorder_stopped",
            written=self._written,
            dropped=self._dropped,
            flush_failures=self._flush_failures,
        )

    def stats(self) -> dict[str, int]:
        return {
            "queued": self._queue.qsize(),
            "written": self._written,
            "dropped": self._dropped,
            "flush_failures": self._flush_failures,
        }

    # -- hot path ----------------------------------------------------

    def record(self, event: dict[str, Any]) -> None:
        """Enqueue one usage row. Never raises, never blocks, never awaits."""
        if not getattr(settings, "llm_usage_enabled", True):
            return
        try:
            self._emit_prometheus(event)
        except Exception:  # metrics must never break metering
            pass
        try:
            self._queue.put_nowait(event)
        except asyncio.QueueFull:
            self._dropped += 1
            if self._dropped % 100 == 1:
                logger.warning("llm.usage.dropped", dropped=self._dropped)
            return
        # Workers and tests may record before an explicit start(); attach here.
        if self._task is None or self._task.done():
            self.start()

    def _emit_prometheus(self, event: dict[str, Any]) -> None:
        registry = get_metrics_registry()
        labels = {
            "operation": str(event.get("operation") or "unknown"),
            "model": str(event.get("model_version") or event.get("model") or "unknown"),
            "kind": str(event.get("call_kind") or "generate"),
        }
        for field, kind in (
            ("prompt_tokens", "input"),
            ("cached_prompt_tokens", "cached_input"),
            ("output_tokens", "output"),
            ("thoughts_tokens", "thoughts"),
            ("tool_prompt_tokens", "tool_input"),
        ):
            value = int(event.get(field) or 0)
            if value:
                registry.incr("prism_llm_tokens_total", value, token_kind=kind, **labels)
        registry.incr(
            "prism_llm_requests_total",
            1.0,
            status=str(event.get("status") or "ok"),
            **labels,
        )
        cost = event.get("cost_usd")
        if cost is not None:
            registry.incr("prism_llm_cost_usd_total", float(cost), **labels)
        latency = event.get("latency_ms")
        if latency is not None:
            registry.observe("prism_llm_latency_ms", float(latency), **labels)

    # -- flusher -----------------------------------------------------

    async def _run(self) -> None:
        interval = float(getattr(settings, "llm_usage_flush_interval_sec", 2.0) or 2.0)
        while True:
            try:
                await asyncio.sleep(interval)
                await self._drain_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._flush_failures += 1
                logger.warning("llm.usage.flush_failed", error=str(exc))

    async def _drain_once(self, *, final: bool = False) -> None:
        batch_size = int(getattr(settings, "llm_usage_flush_batch", 200) or 200)
        while True:
            batch: list[dict[str, Any]] = []
            while len(batch) < batch_size:
                try:
                    batch.append(self._queue.get_nowait())
                except asyncio.QueueEmpty:
                    break
            if not batch:
                return
            try:
                await self._write(batch)
                self._written += len(batch)
            except Exception as exc:
                self._flush_failures += 1
                logger.warning(
                    "llm.usage.write_failed", error=str(exc), rows=len(batch), final=final
                )
                # The rows are lost either way; re-queueing would spin forever
                # against a database that is down while the queue keeps filling.
            if self._queue.empty():
                return

    async def _write(self, batch: list[dict[str, Any]]) -> None:
        from app.db.session import async_session_factory

        rows = [self._to_event_row(event) for event in batch]
        buckets = self._rollup(rows)
        async with async_session_factory() as session:
            stmt = pg_insert(LlmUsageEvent).values(rows)
            # A retried flush can resubmit the same Vertex response.
            stmt = stmt.on_conflict_do_nothing(
                index_elements=["vendor_response_id"],
                # The unique index is partial, so its predicate must be restated
                # for Postgres to match it.
                index_where=text("vendor_response_id IS NOT NULL"),
            )
            await session.execute(stmt)
            if buckets:
                await session.execute(self._rollup_stmt(buckets))
            await session.commit()

    @staticmethod
    def _to_event_row(event: dict[str, Any]) -> dict[str, Any]:
        cost = event.get("cost_usd")
        return {
            "id": uuid.uuid4(),
            "user_id": _as_uuid(event.get("user_id")),
            "org_id": _as_uuid(event.get("org_id")),
            "project_id": _as_uuid(event.get("project_id")),
            "conversation_id": _as_uuid(event.get("conversation_id")),
            "operation": _trim(event.get("operation") or "unknown", 64),
            "pool": _trim(event.get("pool") or "default", 32),
            "provider": _trim(event.get("provider") or "vertex", 32),
            "model": _trim(event.get("model") or "", 128) or "",
            "model_version": _trim(event.get("model_version"), 128),
            "traffic_type": _trim(event.get("traffic_type"), 32),
            "call_kind": _trim(event.get("call_kind") or "generate", 16),
            "attempt": int(event.get("attempt") or 0),
            "prompt_tokens": int(event.get("prompt_tokens") or 0),
            "cached_prompt_tokens": int(event.get("cached_prompt_tokens") or 0),
            "output_tokens": int(event.get("output_tokens") or 0),
            "thoughts_tokens": int(event.get("thoughts_tokens") or 0),
            "tool_prompt_tokens": int(event.get("tool_prompt_tokens") or 0),
            "total_tokens": int(event.get("total_tokens") or 0),
            "modality_json": event.get("modality_json"),
            "finish_reason": _trim(event.get("finish_reason"), 32),
            "status": _trim(event.get("status") or "ok", 16),
            "error_code": _trim(event.get("error_code"), 64),
            "latency_ms": event.get("latency_ms"),
            "ttft_ms": event.get("ttft_ms"),
            "usage_source": _trim(event.get("usage_source") or "reported", 16),
            "cost_usd": Decimal(str(cost)) if cost is not None else None,
            "pricing_version": _trim(event.get("pricing_version"), 32),
            "vendor_response_id": _trim(event.get("vendor_response_id"), 128),
            "correlation_id": _trim(event.get("correlation_id"), 128),
            "billing_actor": _trim(event.get("billing_actor") or "user", 16),
            "error_message": _trim(event.get("error_message"), 2000),
            "created_at": event.get("created_at") or datetime.now(UTC),
        }

    @staticmethod
    def _rollup(rows: list[dict[str, Any]]) -> dict[tuple, dict[str, Any]]:
        buckets: dict[tuple, dict[str, Any]] = {}
        for row in rows:
            day: date = row["created_at"].astimezone(UTC).date()
            key = (
                day,
                row["user_id"] or NIL_UUID,
                row["org_id"] or NIL_UUID,
                row["project_id"] or NIL_UUID,
                row["operation"],
                row["model_version"] or row["model"] or "unknown",
                row["traffic_type"] or "UNSPECIFIED",
            )
            bucket = buckets.get(key)
            if bucket is None:
                bucket = defaultdict(int)
                bucket.update(dict(zip(_ROLLUP_KEYS, key, strict=True)))
                bucket["cost_usd"] = Decimal("0")
                buckets[key] = bucket
            bucket["requests"] += 1
            if row["status"] != "ok":
                bucket["errors"] += 1
            for field in _TOKEN_FIELDS:
                bucket[field] += row[field]
            bucket["latency_ms_sum"] += int(row["latency_ms"] or 0)
            if row["cost_usd"] is not None:
                bucket["cost_usd"] += row["cost_usd"]
        return buckets

    @staticmethod
    def _rollup_stmt(buckets: dict[tuple, dict[str, Any]]):
        values = []
        for bucket in buckets.values():
            row = {key: bucket[key] for key in _ROLLUP_KEYS}
            row["id"] = uuid.uuid4()
            for field in _ROLLUP_SUMS:
                row[field] = int(bucket.get(field, 0))
            row["cost_usd"] = bucket["cost_usd"]
            row["updated_at"] = datetime.now(UTC)
            values.append(row)
        stmt = pg_insert(LlmUsageDaily).values(values)
        excluded = stmt.excluded
        return stmt.on_conflict_do_update(
            constraint="uq_llm_usage_daily_bucket",
            set_={
                **{
                    field: getattr(LlmUsageDaily, field) + getattr(excluded, field)
                    for field in _ROLLUP_SUMS
                },
                "cost_usd": LlmUsageDaily.cost_usd + excluded.cost_usd,
                "updated_at": excluded.updated_at,
            },
        )


_recorder: UsageRecorder | None = None


def get_usage_recorder() -> UsageRecorder:
    global _recorder
    if _recorder is None:
        _recorder = UsageRecorder(
            max_queue=int(getattr(settings, "llm_usage_queue_max", 10_000) or 10_000)
        )
    return _recorder


def start_usage_recorder() -> None:
    if not getattr(settings, "llm_usage_enabled", True):
        logger.info("llm.usage.recorder_disabled")
        return
    get_usage_recorder().start()


async def stop_usage_recorder() -> None:
    global _recorder
    if _recorder is None:
        return
    await _recorder.stop()
    _recorder = None


def record_usage(event: dict[str, Any]) -> None:
    get_usage_recorder().record(event)
