from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field


class UserRegisterRequest(BaseModel):
    email: EmailStr = Field(..., examples=["dev@example.com"])


class UserRegisterResponse(BaseModel):
    id: UUID
    email: str
    is_active: bool
    created_at: datetime
    api_key: str = Field(..., description="Plaintext key — shown once at registration")
    api_key_prefix: str
    message: str = "Store this API key securely. It will not be shown again."


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    email: str
    is_active: bool
    created_at: datetime


class ApiKeyIssueResponse(BaseModel):
    user_id: UUID
    api_key: str = Field(..., description="Plaintext key — shown once at issuance only")
    api_key_prefix: str
    message: str = "Store this key securely. It will not be shown again."
