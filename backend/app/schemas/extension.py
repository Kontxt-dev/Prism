from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.gpt import GPTContextSymbol, GPTLogEvent, GPTMemoryHit, GPTWorkItem


class ExtensionClaimRequest(BaseModel):
    code: str = Field(..., min_length=5, max_length=16)
    provider: str = Field(default="chatgpt", max_length=32)
    browser: str | None = Field(default=None, max_length=32)
    extension_version: str | None = Field(default=None, max_length=32)


class ExtensionDeviceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    provider: str
    token_prefix: str
    device_token: str | None = None
    created_at: datetime


class ExtensionDeviceDetailResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    provider: str
    token_prefix: str
    browser: str | None = None
    extension_version: str | None = None
    is_online: bool = False
    last_seen_at: datetime | None = None
    created_at: datetime


class ExtensionClaudeCodeUsageRequest(BaseModel):
    claude_session_id: str | None = Field(default=None, max_length=128)
    project_name: str | None = Field(default=None, max_length=255)
    model: str = Field(..., min_length=1, max_length=128)
    input_tokens: int = Field(default=0, ge=0)
    cache_creation_tokens: int = Field(default=0, ge=0)
    cache_read_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    message_count: int = Field(default=1, ge=1, le=1000)


class ExtensionContextRequest(BaseModel):
    project_id: UUID | None = None
    project_name: str | None = Field(default=None, max_length=255)
    query: str = Field(..., min_length=1, max_length=1000)
    limit: int = Field(default=12, ge=1, le=20)
    external_conversation_id: str | None = Field(default=None, max_length=128)


class ExtensionIntentRequest(BaseModel):
    """Fast routing signal for Claude Code hooks (same brain as chat/assembler)."""

    project_name: str = Field(..., min_length=1, max_length=255)
    query: str = Field(..., min_length=1, max_length=1000)


class ExtensionIntentResponse(BaseModel):
    project_name: str
    query: str
    goal: str
    needs_code: bool
    needs_logs: bool
    needs_metrics: bool
    needs_tickets: bool
    confidence: float
    source: str
    query_class: str | None = None
    has_log_binding: bool = False
    has_metrics_binding: bool = False


class ExtensionLogsRequest(BaseModel):
    project_name: str = Field(..., min_length=1, max_length=255)
    query: str = Field(..., min_length=1, max_length=1000)
    limit: int = Field(default=12, ge=1, le=40)


class ExtensionMetricsRequest(BaseModel):
    project_name: str = Field(..., min_length=1, max_length=255)
    query: str = Field(..., min_length=1, max_length=1000)
    limit: int = Field(default=8, ge=1, le=20)
    promql: str | None = Field(default=None, max_length=4000)


class ExtensionContextResponse(BaseModel):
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
    mode: str = "grounded"
    instructions: str = (
        "Answer ONLY using the Prism evidence below. Cite file paths and line ranges. "
        "If evidence is thin or missing, say so — do not invent modules or APIs."
    )


class ExtensionCodeOutlineRequest(BaseModel):
    project_name: str = Field(..., min_length=1, max_length=255)
    file_path: str = Field(..., min_length=1, max_length=1024)


class ExtensionCodeSymbolRequest(BaseModel):
    project_name: str = Field(..., min_length=1, max_length=255)
    name: str = Field(..., min_length=1, max_length=255)
    file_path: str | None = Field(default=None, max_length=1024)
    limit: int = Field(default=5, ge=1, le=10)


class ExtensionTicketRequest(BaseModel):
    project_name: str = Field(..., min_length=1, max_length=255)
    work_key: str = Field(..., min_length=1, max_length=128)


class ExtensionRememberRequest(BaseModel):
    project_name: str = Field(..., min_length=1, max_length=255)
    text: str = Field(..., min_length=1, max_length=2000)
    file_path: str | None = Field(default=None, max_length=1024)
