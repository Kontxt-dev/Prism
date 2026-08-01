from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.gpt import GPTContextSymbol, GPTMemoryHit, GPTWorkItem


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


class ExtensionContextRequest(BaseModel):
    project_id: UUID | None = None
    project_name: str | None = Field(default=None, max_length=255)
    query: str = Field(..., min_length=1, max_length=8000)
    limit: int = Field(default=12, ge=1, le=20)
    external_conversation_id: str | None = Field(default=None, max_length=128)


class ExtensionContextResponse(BaseModel):
    session_id: UUID
    project_id: UUID
    project_name: str
    query: str
    symbols: list[GPTContextSymbol]
    memories: list[GPTMemoryHit] = Field(default_factory=list)
    work_items: list[GPTWorkItem] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    confidence: float = 0.0
    query_class: str | None = None
    pack: dict | None = None
    answerability: dict | None = None
    retrieval_trace: dict | None = None
    architecture_note: str | None = None
    instructions: str = (
        "Answer ONLY using the Prism evidence below. Cite file paths and line ranges. "
        "If evidence is thin or missing, say so — do not invent modules or APIs."
    )
    formatted_prompt: str = ""
    intent: dict | None = None
    spec: dict | None = None
    anchors: dict | None = None
    contract_kind: str | None = None
    needs_grill: bool = False
    grill_questions: list[str] = Field(default_factory=list)
