"""Gemini token-usage and cost reporting.

Scope note: these endpoints cover Vertex Gemini calls only. Embedding and
rerank spend (Voyage) is deliberately not metered here, so the figures are
"Gemini spend", not a complete invoice.
"""

from __future__ import annotations

import csv
import io
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import enforce_auth_read_rate_limit, get_current_user, get_db, get_user_service
from app.core.exceptions import NotFoundError, ValidationError
from app.db.models.user import User
from app.infrastructure.llm_pricing import PRICING_VERSION, find_rate
from app.repositories.claude_code_usage_repository import ClaudeCodeUsageRepository
from app.repositories.usage_repository import UsageRepository
from app.schemas.usage import (
    ClaudeCodeUsageBreakdownRow,
    ClaudeCodeUsageDayRow,
    ClaudeCodeUsageEventResponse,
    ClaudeCodeUsageEventsResponse,
    ClaudeCodeUsageSeriesResponse,
    ClaudeCodeUsageSummaryResponse,
    ClaudeCodeUsageTotals,
    TeamUsageResponse,
    UsageEventsResponse,
    UsageSeriesResponse,
    UsageSummaryResponse,
)
from app.services.user_service import UserService

router = APIRouter(prefix="/usage", tags=["usage"])

MAX_RANGE_DAYS = 400


def _range(
    start: date | None, end: date | None, *, default_days: int = 30
) -> tuple[date, date]:
    today = datetime.now(UTC).date()
    resolved_end = end or today
    resolved_start = start or (resolved_end - timedelta(days=default_days - 1))
    if resolved_start > resolved_end:
        raise ValidationError("`from` must not be after `to`")
    if (resolved_end - resolved_start).days > MAX_RANGE_DAYS:
        raise ValidationError(f"Range is limited to {MAX_RANGE_DAYS} days")
    return resolved_start, resolved_end


def _is_priced(by_model: list[dict[str, Any]]) -> bool:
    if not by_model:
        return True
    return any(find_rate(row["key"]) is not None for row in by_model)


async def _require_team(
    current_user: User, user_service: UserService, team_id: UUID | None
):
    """Only owners/admins may see another member's spend."""
    row = await user_service._orgs().get_user_team(current_user.id)
    if row is None:
        raise NotFoundError("Team", str(current_user.id))
    org, membership = row
    if team_id is not None and org.id != team_id:
        raise NotFoundError("Team", str(team_id))
    await user_service.require_team_admin(current_user.id, org.id)
    return org, membership


@router.get("/me/summary", response_model=UsageSummaryResponse)
async def my_usage_summary(
    start: date | None = Query(default=None, alias="from"),
    end: date | None = Query(default=None, alias="to"),
    project_id: UUID | None = Query(default=None),
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> UsageSummaryResponse:
    start_day, end_day = _range(start, end)
    repo = UsageRepository(db)
    scope: dict[str, Any] = {
        "start": start_day,
        "end": end_day,
        "user_ids": [current_user.id],
        "project_id": project_id,
    }
    by_model = await repo.by_model(**scope)
    return UsageSummaryResponse(
        start=start_day,
        end=end_day,
        priced=_is_priced(by_model),
        pricing_version=PRICING_VERSION,
        totals=await repo.totals(**scope),
        by_operation=await repo.by_operation(**scope),
        by_model=by_model,
        by_project=await repo.by_project(**scope),
    )


@router.get("/me/series", response_model=UsageSeriesResponse)
async def my_usage_series(
    start: date | None = Query(default=None, alias="from"),
    end: date | None = Query(default=None, alias="to"),
    project_id: UUID | None = Query(default=None),
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> UsageSeriesResponse:
    start_day, end_day = _range(start, end)
    repo = UsageRepository(db)
    scope: dict[str, Any] = {
        "start": start_day,
        "end": end_day,
        "user_ids": [current_user.id],
        "project_id": project_id,
    }
    return UsageSeriesResponse(
        start=start_day,
        end=end_day,
        series=await repo.series(**scope),
        stacked=await repo.series_by_operation(**scope),
    )


@router.get("/me/events", response_model=UsageEventsResponse)
async def my_usage_events(
    start: date | None = Query(default=None, alias="from"),
    end: date | None = Query(default=None, alias="to"),
    operation: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    before: datetime | None = Query(default=None),
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> UsageEventsResponse:
    start_day, end_day = _range(start, end)
    rows = await UsageRepository(db).events(
        user_ids=[current_user.id],
        start=datetime.combine(start_day, datetime.min.time(), tzinfo=UTC),
        end=datetime.combine(end_day, datetime.max.time(), tzinfo=UTC),
        operation=operation,
        limit=limit,
        before=before,
    )
    return UsageEventsResponse(
        events=rows,
        next_before=rows[-1].created_at if len(rows) == limit else None,
    )


@router.get("/team/summary", response_model=TeamUsageResponse)
async def team_usage_summary(
    start: date | None = Query(default=None, alias="from"),
    end: date | None = Query(default=None, alias="to"),
    team_id: UUID | None = Query(default=None),
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    current_user: User = Depends(get_current_user),
    user_service: UserService = Depends(get_user_service),
    db: AsyncSession = Depends(get_db),
) -> TeamUsageResponse:
    org, _membership = await _require_team(current_user, user_service, team_id)
    start_day, end_day = _range(start, end)
    repo = UsageRepository(db)
    scope: dict[str, Any] = {"start": start_day, "end": end_day, "org_id": org.id}
    return TeamUsageResponse(
        start=start_day,
        end=end_day,
        team_id=org.id,
        team_name=org.name,
        totals=await repo.totals(**scope),
        members=await repo.by_member(org_id=org.id, start=start_day, end=end_day),
        by_operation=await repo.by_operation(**scope),
    )


@router.get("/export.csv")
async def export_usage_csv(
    start: date | None = Query(default=None, alias="from"),
    end: date | None = Query(default=None, alias="to"),
    scope_name: str = Query(default="me", alias="scope", pattern="^(me|team)$"),
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    current_user: User = Depends(get_current_user),
    user_service: UserService = Depends(get_user_service),
    db: AsyncSession = Depends(get_db),
) -> Response:
    start_day, end_day = _range(start, end)
    repo = UsageRepository(db)
    buffer = io.StringIO()
    writer = csv.writer(buffer)

    if scope_name == "team":
        org, _ = await _require_team(current_user, user_service, None)
        writer.writerow(
            [
                "user_id",
                "email",
                "requests",
                "input_tokens",
                "cached_input_tokens",
                "output_tokens",
                "thinking_tokens",
                "total_tokens",
                "cost_usd",
            ]
        )
        for row in await repo.by_member(org_id=org.id, start=start_day, end=end_day):
            writer.writerow(
                [
                    row["user_id"],
                    row.get("email") or "",
                    row["requests"],
                    row["billable_input_tokens"],
                    row["cached_prompt_tokens"],
                    row["output_tokens"],
                    row["thoughts_tokens"],
                    row["total_tokens"],
                    f"{row['cost_usd']:.6f}",
                ]
            )
        filename = f"gemini-usage-team-{start_day}-{end_day}.csv"
    else:
        writer.writerow(
            [
                "operation",
                "requests",
                "input_tokens",
                "cached_input_tokens",
                "output_tokens",
                "thinking_tokens",
                "total_tokens",
                "cost_usd",
            ]
        )
        rows = await repo.by_operation(
            start=start_day, end=end_day, user_ids=[current_user.id]
        )
        for row in rows:
            writer.writerow(
                [
                    row["key"],
                    row["requests"],
                    row["billable_input_tokens"],
                    row["cached_prompt_tokens"],
                    row["output_tokens"],
                    row["thoughts_tokens"],
                    row["total_tokens"],
                    f"{row['cost_usd']:.6f}",
                ]
            )
        filename = f"gemini-usage-{start_day}-{end_day}.csv"

    return Response(
        content=buffer.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/claude-code/summary", response_model=ClaudeCodeUsageSummaryResponse)
async def my_claude_code_usage_summary(
    start: date | None = Query(default=None, alias="from"),
    end: date | None = Query(default=None, alias="to"),
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ClaudeCodeUsageSummaryResponse:
    start_day, end_day = _range(start, end)
    repo = ClaudeCodeUsageRepository(db)
    scope: dict[str, Any] = {"start": start_day, "end": end_day, "user_ids": [current_user.id]}
    return ClaudeCodeUsageSummaryResponse(
        start=start_day,
        end=end_day,
        totals=ClaudeCodeUsageTotals(**await repo.totals(**scope)),
        by_model=[ClaudeCodeUsageBreakdownRow(**row) for row in await repo.by_model(**scope)],
    )


@router.get("/claude-code/series", response_model=ClaudeCodeUsageSeriesResponse)
async def my_claude_code_usage_series(
    start: date | None = Query(default=None, alias="from"),
    end: date | None = Query(default=None, alias="to"),
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ClaudeCodeUsageSeriesResponse:
    start_day, end_day = _range(start, end)
    repo = ClaudeCodeUsageRepository(db)
    scope: dict[str, Any] = {"start": start_day, "end": end_day, "user_ids": [current_user.id]}
    return ClaudeCodeUsageSeriesResponse(
        start=start_day,
        end=end_day,
        series=[ClaudeCodeUsageDayRow(**row) for row in await repo.series(**scope)],
    )


@router.get("/claude-code/events", response_model=ClaudeCodeUsageEventsResponse)
async def my_claude_code_usage_events(
    start: date | None = Query(default=None, alias="from"),
    end: date | None = Query(default=None, alias="to"),
    limit: int = Query(default=50, ge=1, le=200),
    before: datetime | None = Query(default=None),
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ClaudeCodeUsageEventsResponse:
    start_day, end_day = _range(start, end)
    rows = await ClaudeCodeUsageRepository(db).events(
        user_ids=[current_user.id],
        start=datetime.combine(start_day, datetime.min.time(), tzinfo=UTC),
        end=datetime.combine(end_day, datetime.max.time(), tzinfo=UTC),
        limit=limit,
        before=before,
    )
    return ClaudeCodeUsageEventsResponse(
        events=[ClaudeCodeUsageEventResponse.model_validate(r) for r in rows],
        next_before=rows[-1].created_at if len(rows) == limit else None,
    )
