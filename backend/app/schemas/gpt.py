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
    limit: int = Field(default=8, ge=1, le=15)
    external_conversation_id: str | None = Field(default=None, max_length=128)


class GPTContextSymbol(BaseModel):
    qualified_name: str
    file_path: str
    lines: str
    signature: str | None = None
    summary: str | None = None


class GPTContextResponse(BaseModel):
    session_id: UUID
    project_id: UUID
    project_name: str
    query: str
    symbols: list[GPTContextSymbol]
    architecture_note: str | None = None
    instructions: str = (
        "After answering the user, call completeGptSession with this session_id "
        "and a short summary of your answer."
    )


class GPTCompleteSessionRequest(BaseModel):
    response_summary: str = Field(..., min_length=1, max_length=4000)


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
    response_summary: str = Field(..., min_length=1, max_length=4000)
