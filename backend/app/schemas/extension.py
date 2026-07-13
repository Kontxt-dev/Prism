from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.gpt import GPTContextSymbol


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
    query: str = Field(..., min_length=1, max_length=1000)
    limit: int = Field(default=8, ge=1, le=15)
    external_conversation_id: str | None = Field(default=None, max_length=128)


class ExtensionContextResponse(BaseModel):
    session_id: UUID
    project_id: UUID
    project_name: str
    query: str
    symbols: list[GPTContextSymbol]
    architecture_note: str | None = None
