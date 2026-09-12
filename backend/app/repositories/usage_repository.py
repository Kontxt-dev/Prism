"""Read queries over the Gemini usage rollup and raw events."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.llm_usage import NIL_UUID, LlmUsageDaily, LlmUsageEvent
from app.db.models.user import User

_SUM_COLUMNS = (
    "requests",
    "errors",
    "prompt_tokens",
    "cached_prompt_tokens",
    "output_tokens",
    "thoughts_tokens",
    "tool_prompt_tokens",
    "total_tokens",
)


def _totals_columns() -> list[Any]:
    columns: list[Any] = [
        func.coalesce(func.sum(getattr(LlmUsageDaily, name)), 0).label(name)
        for name in _SUM_COLUMNS
    ]
    columns.append(func.coalesce(func.sum(LlmUsageDaily.cost_usd), 0).label("cost_usd"))
    columns.append(
        func.coalesce(func.sum(LlmUsageDaily.latency_ms_sum), 0).label("latency_ms_sum")
    )
    return columns


def _row_to_totals(row: Any) -> dict[str, Any]:
    mapping = row._mapping if row is not None else {}
    out = {name: int(mapping.get(name) or 0) for name in _SUM_COLUMNS}
    out["cost_usd"] = float(mapping.get("cost_usd") or 0)
    latency_sum = int(mapping.get("latency_ms_sum") or 0)
    out["avg_latency_ms"] = int(latency_sum / out["requests"]) if out["requests"] else 0
    out["avg_cost_usd"] = (out["cost_usd"] / out["requests"]) if out["requests"] else 0.0
    billable_input = max(0, out["prompt_tokens"] - out["cached_prompt_tokens"])
    denominator = out["prompt_tokens"] or 0
    out["cache_hit_ratio"] = (
        (out["cached_prompt_tokens"] / denominator) if denominator else 0.0
    )
    out["billable_input_tokens"] = billable_input
    return out


class UsageRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # -- scoping ------------------------------------------------------

    def _scope(
        self,
        stmt: Select,
        *,
        start: date,
        end: date,
        user_ids: list[UUID] | None = None,
        org_id: UUID | None = None,
        project_id: UUID | None = None,
    ) -> Select:
        stmt = stmt.where(LlmUsageDaily.day >= start, LlmUsageDaily.day <= end)
        if user_ids is not None:
            stmt = stmt.where(LlmUsageDaily.user_id.in_(user_ids))
        if org_id is not None:
            stmt = stmt.where(LlmUsageDaily.org_id == org_id)
        if project_id is not None:
            stmt = stmt.where(LlmUsageDaily.project_id == project_id)
        return stmt

    # -- aggregates ---------------------------------------------------

    async def totals(self, **scope: Any) -> dict[str, Any]:
        stmt = self._scope(select(*_totals_columns()), **scope)
        row = (await self._session.execute(stmt)).first()
        return _row_to_totals(row)

    async def grouped(self, column: Any, **scope: Any) -> list[dict[str, Any]]:
        stmt = self._scope(
            select(column.label("key"), *_totals_columns()).group_by(column), **scope
        )
        stmt = stmt.order_by(func.coalesce(func.sum(LlmUsageDaily.cost_usd), 0).desc())
        rows = (await self._session.execute(stmt)).all()
        out: list[dict[str, Any]] = []
        for row in rows:
            entry = _row_to_totals(row)
            key = row._mapping.get("key")
            entry["key"] = str(key) if key is not None else "unknown"
            out.append(entry)
        return out

    async def by_operation(self, **scope: Any) -> list[dict[str, Any]]:
        return await self.grouped(LlmUsageDaily.operation, **scope)

    async def by_model(self, **scope: Any) -> list[dict[str, Any]]:
        return await self.grouped(LlmUsageDaily.model_version, **scope)

    async def by_project(self, **scope: Any) -> list[dict[str, Any]]:
        rows = await self.grouped(LlmUsageDaily.project_id, **scope)
        # The rollup stores a sentinel instead of NULL so its unique key works.
        for row in rows:
            if row["key"] == str(NIL_UUID):
                row["key"] = ""
        return rows

    async def series(self, **scope: Any) -> list[dict[str, Any]]:
        stmt = self._scope(
            select(LlmUsageDaily.day.label("key"), *_totals_columns()).group_by(
                LlmUsageDaily.day
            ),
            **scope,
        ).order_by(LlmUsageDaily.day.asc())
        rows = (await self._session.execute(stmt)).all()
        out: list[dict[str, Any]] = []
        for row in rows:
            entry = _row_to_totals(row)
            entry["day"] = row._mapping["key"].isoformat()
            out.append(entry)
        return out

    async def series_by_operation(self, **scope: Any) -> list[dict[str, Any]]:
        """Daily cost split by operation — the stacked-bar data for the UI."""
        stmt = self._scope(
            select(
                LlmUsageDaily.day.label("day"),
                LlmUsageDaily.operation.label("operation"),
                func.coalesce(func.sum(LlmUsageDaily.cost_usd), 0).label("cost_usd"),
                func.coalesce(func.sum(LlmUsageDaily.total_tokens), 0).label("total_tokens"),
            ).group_by(LlmUsageDaily.day, LlmUsageDaily.operation),
            **scope,
        ).order_by(LlmUsageDaily.day.asc())
        rows = (await self._session.execute(stmt)).all()
        return [
            {
                "day": row._mapping["day"].isoformat(),
                "operation": row._mapping["operation"],
                "cost_usd": float(row._mapping["cost_usd"] or 0),
                "total_tokens": int(row._mapping["total_tokens"] or 0),
            }
            for row in rows
        ]

    async def by_member(
        self, *, org_id: UUID, start: date, end: date
    ) -> list[dict[str, Any]]:
        stmt = (
            select(
                LlmUsageDaily.user_id.label("key"),
                User.email.label("email"),
                User.full_name.label("full_name"),
                *_totals_columns(),
            )
            .join(User, User.id == LlmUsageDaily.user_id, isouter=True)
            .where(
                LlmUsageDaily.org_id == org_id,
                LlmUsageDaily.day >= start,
                LlmUsageDaily.day <= end,
            )
            .group_by(LlmUsageDaily.user_id, User.email, User.full_name)
            .order_by(func.coalesce(func.sum(LlmUsageDaily.cost_usd), 0).desc())
        )
        rows = (await self._session.execute(stmt)).all()
        out: list[dict[str, Any]] = []
        for row in rows:
            entry = _row_to_totals(row)
            key = row._mapping["key"]
            entry["user_id"] = "" if key == NIL_UUID else str(key)
            entry["email"] = row._mapping.get("email")
            entry["full_name"] = row._mapping.get("full_name")
            out.append(entry)
        return out

    # -- drill-down ---------------------------------------------------

    async def events(
        self,
        *,
        user_ids: list[UUID] | None = None,
        org_id: UUID | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        operation: str | None = None,
        limit: int = 50,
        before: datetime | None = None,
    ) -> list[LlmUsageEvent]:
        stmt = select(LlmUsageEvent).order_by(LlmUsageEvent.created_at.desc())
        if user_ids is not None:
            stmt = stmt.where(LlmUsageEvent.user_id.in_(user_ids))
        if org_id is not None:
            stmt = stmt.where(LlmUsageEvent.org_id == org_id)
        if start is not None:
            stmt = stmt.where(LlmUsageEvent.created_at >= start)
        if end is not None:
            stmt = stmt.where(LlmUsageEvent.created_at <= end)
        if operation:
            stmt = stmt.where(LlmUsageEvent.operation == operation)
        if before is not None:
            stmt = stmt.where(LlmUsageEvent.created_at < before)
        rows = await self._session.execute(stmt.limit(max(1, min(limit, 500))))
        return list(rows.scalars().all())

    async def purge_expired_events(self, *, older_than: datetime) -> int:
        from sqlalchemy import delete

        result = await self._session.execute(
            delete(LlmUsageEvent).where(LlmUsageEvent.created_at < older_than)
        )
        return int(result.rowcount or 0)


def nil_safe_uuid(value: str | None) -> uuid.UUID | None:
    if not value:
        return None
    try:
        return uuid.UUID(value)
    except ValueError:
        return None
