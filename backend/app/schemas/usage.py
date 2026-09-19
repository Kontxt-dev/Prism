from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel, Field


class UsageTotals(BaseModel):
    requests: int = 0
    errors: int = 0
    prompt_tokens: int = 0
    cached_prompt_tokens: int = 0
    billable_input_tokens: int = 0
    output_tokens: int = 0
    thoughts_tokens: int = 0
    tool_prompt_tokens: int = 0
    total_tokens: int = 0
    cost_usd: float = 0.0
    avg_cost_usd: float = 0.0
    avg_latency_ms: int = 0
    cache_hit_ratio: float = 0.0


class UsageBreakdownRow(UsageTotals):
    key: str


class UsageDayRow(UsageTotals):
    day: str


class UsageStackPoint(BaseModel):
    day: str
    operation: str
    cost_usd: float
    total_tokens: int


class UsageSummaryResponse(BaseModel):
    start: date
    end: date
    # Vertex Gemini only — embedding and rerank spend is not included.
    provider: str = "vertex"
    priced: bool = Field(
        default=True,
        description="False when no call in range matched a known price, so cost is unreliable.",
    )
    pricing_version: str
    totals: UsageTotals
    by_operation: list[UsageBreakdownRow] = []
    by_model: list[UsageBreakdownRow] = []
    by_project: list[UsageBreakdownRow] = []


class UsageSeriesResponse(BaseModel):
    start: date
    end: date
    series: list[UsageDayRow] = []
    stacked: list[UsageStackPoint] = []


class UsageEventResponse(BaseModel):
    id: UUID
    created_at: datetime
    operation: str
    pool: str
    model: str
    model_version: str | None = None
    traffic_type: str | None = None
    call_kind: str
    attempt: int
    status: str
    finish_reason: str | None = None
    prompt_tokens: int
    cached_prompt_tokens: int
    output_tokens: int
    thoughts_tokens: int
    tool_prompt_tokens: int
    total_tokens: int
    cost_usd: float | None = None
    latency_ms: int | None = None
    ttft_ms: int | None = None
    usage_source: str
    billing_actor: str
    project_id: UUID | None = None
    conversation_id: UUID | None = None
    error_code: str | None = None

    model_config = {"from_attributes": True, "protected_namespaces": ()}


class UsageEventsResponse(BaseModel):
    events: list[UsageEventResponse] = []
    next_before: datetime | None = None


class TeamUsageMemberRow(UsageTotals):
    user_id: str
    email: str | None = None
    full_name: str | None = None


class TeamUsageResponse(BaseModel):
    start: date
    end: date
    team_id: UUID
    team_name: str
    totals: UsageTotals
    members: list[TeamUsageMemberRow] = []
    by_operation: list[UsageBreakdownRow] = []


class ClaudeCodeUsageTotals(BaseModel):
    input_tokens: int = 0
    cache_creation_tokens: int = 0
    cache_read_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    message_count: int = 0


class ClaudeCodeUsageBreakdownRow(ClaudeCodeUsageTotals):
    key: str


class ClaudeCodeUsageDayRow(ClaudeCodeUsageTotals):
    day: str


class ClaudeCodeUsageSummaryResponse(BaseModel):
    start: date
    end: date
    totals: ClaudeCodeUsageTotals
    by_model: list[ClaudeCodeUsageBreakdownRow] = []


class ClaudeCodeUsageSeriesResponse(BaseModel):
    start: date
    end: date
    series: list[ClaudeCodeUsageDayRow] = []


class ClaudeCodeUsageEventResponse(BaseModel):
    id: UUID
    created_at: datetime
    project_name: str | None = None
    claude_session_id: str | None = None
    model: str
    input_tokens: int
    cache_creation_tokens: int
    cache_read_tokens: int
    output_tokens: int
    total_tokens: int
    message_count: int

    model_config = {"from_attributes": True, "protected_namespaces": ()}


class ClaudeCodeUsageEventsResponse(BaseModel):
    events: list[ClaudeCodeUsageEventResponse] = []
    next_before: datetime | None = None
