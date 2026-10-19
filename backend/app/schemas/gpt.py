from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class GPTProjectSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    index_status: str


class GPTContextRequest(BaseModel):
    project_id: UUID | None = None
    project_name: str | None = Field(default=None, max_length=255)
    query: str = Field(..., min_length=1, max_length=1000)
    limit: int = Field(default=12, ge=1, le=20)
    external_conversation_id: str | None = Field(default=None, max_length=128)


class GPTContextSymbol(BaseModel):
    qualified_name: str
    file_path: str
    lines: str
    signature: str | None = None
    summary: str | None = None
    code: str | None = None
    score: float | None = None
    match_channels: list[str] | None = None
    channel_scores: dict[str, float] | None = None
    kind: str | None = None


class GPTMemoryHit(BaseModel):
    kind: str = "episode"
    session_id: str | None = None
    provider: str | None = None
    query_text: str | None = None
    response_summary: str | None = None
    fact_text: str | None = None
    score: float | None = None
    completed_at: str | None = None
    file_path: str | None = None


class GPTWorkItem(BaseModel):
    kind: str
    key: str | None = None
    title: str | None = None
    status: str | None = None
    url: str | None = None
    file_path: str | None = None
    score: float | None = None
    reason: str | None = None


class GPTLogEvent(BaseModel):
    """Compact application-log card from EventResolver (live or digest cache)."""

    provider: str | None = None
    source: str | None = None  # live | memory | stale_cache
    title: str | None = None
    level: str | None = None
    service: str | None = None
    top_file: str | None = None
    message: str | None = None
    stack_preview: str | None = None
    external_url: str | None = None
    timestamp: str | None = None
    external_id: str | None = None
    score: float | None = None
    trace_id: str | None = None
    request_id: str | None = None
    status_code: str | None = None
    route: str | None = None
    exception_type: str | None = None
    logger: str | None = None
    evidence_quality: str | None = None  # strong | moderate | weak


class GPTContextResponse(BaseModel):
    session_id: UUID
    project_id: UUID
    project_name: str
    query: str
    symbols: list[GPTContextSymbol]
    memories: list[GPTMemoryHit] = Field(default_factory=list)
    work_items: list[GPTWorkItem] = Field(default_factory=list)
    log_events: list[GPTLogEvent] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    confidence: float = 0.0
    query_class: str | None = None
    pack: dict | None = None
    answerability: dict | None = None
    retrieval_trace: dict | None = None
    architecture_note: str | None = None
    evidence_text: str | None = Field(
        default=None,
        description=(
            "Pre-rendered Prism evidence block (code + RUNTIME EVIDENCE logs + "
            "LIVE METRICS dashboards/series). Prefer answering from this text."
        ),
    )
    instructions: str = (
        "Answer ONLY using the Prism evidence below (especially evidence_text, "
        "log_events, and pack.metrics / LIVE METRICS). Cite file paths and line "
        "ranges; for metrics cite series labels or dashboard title/UID/panels. "
        "If evidence is thin or missing, say so — do not invent modules, APIs, "
        "or monitoring data."
    )


class GPTCompleteSessionRequest(BaseModel):
    response_summary: str = Field(..., min_length=1)


class GPTSessionResponse(BaseModel):
    session_id: UUID
    status: str
    completed_at: datetime | None = None


class GPTSessionListItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    project_id: UUID
    provider: str
    query_text: str
    response_summary: str | None
    status: str
    sync_method: str | None
    created_at: datetime
    completed_at: datetime | None


class GPTSessionListResponse(BaseModel):
    items: list[GPTSessionListItem]
    total: int
    limit: int
    offset: int


class GPTManualCompleteRequest(BaseModel):
    session_id: UUID | None = None
    project_id: UUID | None = None
    query_text: str | None = Field(default=None, max_length=1000)
    response_summary: str = Field(..., min_length=1)
