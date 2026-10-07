"""Write + read queries over Claude Code CLI token usage. Tokens and model
only — no cost, since Claude Code hooks never expose pricing (see
ClaudeCodeUsageEvent's docstring)."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.claude_code_usage import ClaudeCodeUsageEvent

_SUM_COLUMNS = (
    "input_tokens",
    "cache_creation_tokens",
    "cache_read_tokens",
    "output_tokens",
    "total_tokens",
    "message_count",
)


def _totals_columns() -> list[Any]:
    return [
        func.coalesce(func.sum(getattr(ClaudeCodeUsageEvent, name)), 0).label(name)
        for name in _SUM_COLUMNS
    ]


def _row_to_totals(row: Any) -> dict[str, Any]:
    mapping = row._mapping if row is not None else {}
    return {name: int(mapping.get(name) or 0) for name in _SUM_COLUMNS}


class ClaudeCodeUsageRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def record(
        self,
        *,
        user_id: UUID | None,
        device_id: UUID | None,
        project_name: str | None,
        claude_session_id: str | None,
        model: str,
        input_tokens: int,
        cache_creation_tokens: int,
        cache_read_tokens: int,
        output_tokens: int,
        message_count: int = 1,
        created_at: datetime,
    ) -> ClaudeCodeUsageEvent:
        total_tokens = input_tokens + cache_creation_tokens + cache_read_tokens + output_tokens
        event = ClaudeCodeUsageEvent(
            user_id=user_id,
            device_id=device_id,
            project_name=project_name,
            claude_session_id=claude_session_id,
            model=model,
            input_tokens=input_tokens,
            cache_creation_tokens=cache_creation_tokens,
            cache_read_tokens=cache_read_tokens,
            output_tokens=output_tokens,
            total_tokens=total_tokens,
            message_count=message_count,
            created_at=created_at,
        )
        self._session.add(event)
        await self._session.flush()
        return event

    def _scope(
        self,
        *,
        start: date,
        end: date,
        user_ids: list[UUID] | None = None,
    ):
        conditions = [
            func.date(ClaudeCodeUsageEvent.created_at) >= start,
            func.date(ClaudeCodeUsageEvent.created_at) <= end,
        ]
        if user_ids is not None:
            conditions.append(ClaudeCodeUsageEvent.user_id.in_(user_ids))
        return conditions

    async def totals(self, **scope: Any) -> dict[str, Any]:
        stmt = select(*_totals_columns()).where(*self._scope(**scope))
        row = (await self._session.execute(stmt)).first()
        return _row_to_totals(row)

    async def by_model(self, **scope: Any) -> list[dict[str, Any]]:
        stmt = (
            select(ClaudeCodeUsageEvent.model.label("key"), *_totals_columns())
            .where(*self._scope(**scope))
            .group_by(ClaudeCodeUsageEvent.model)
            .order_by(func.coalesce(func.sum(ClaudeCodeUsageEvent.total_tokens), 0).desc())
        )
        rows = (await self._session.execute(stmt)).all()
        out: list[dict[str, Any]] = []
        for row in rows:
            entry = _row_to_totals(row)
            entry["key"] = row._mapping.get("key") or "unknown"
            out.append(entry)
        return out

    async def series(self, **scope: Any) -> list[dict[str, Any]]:
        day = func.date(ClaudeCodeUsageEvent.created_at)
        stmt = (
            select(day.label("day"), *_totals_columns())
            .where(*self._scope(**scope))
            .group_by(day)
            .order_by(day.asc())
        )
        rows = (await self._session.execute(stmt)).all()
        out: list[dict[str, Any]] = []
        for row in rows:
            entry = _row_to_totals(row)
            day_value = row._mapping["day"]
            entry["day"] = day_value.isoformat() if hasattr(day_value, "isoformat") else str(day_value)
            out.append(entry)
        return out

    async def events(
        self,
        *,
        user_ids: list[UUID] | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        limit: int = 50,
        before: datetime | None = None,
    ) -> list[ClaudeCodeUsageEvent]:
        stmt = select(ClaudeCodeUsageEvent).order_by(ClaudeCodeUsageEvent.created_at.desc())
        if user_ids is not None:
            stmt = stmt.where(ClaudeCodeUsageEvent.user_id.in_(user_ids))
        if start is not None:
            stmt = stmt.where(ClaudeCodeUsageEvent.created_at >= start)
        if end is not None:
            stmt = stmt.where(ClaudeCodeUsageEvent.created_at <= end)
        if before is not None:
            stmt = stmt.where(ClaudeCodeUsageEvent.created_at < before)
        rows = await self._session.execute(stmt.limit(max(1, min(limit, 500))))
        return list(rows.scalars().all())
