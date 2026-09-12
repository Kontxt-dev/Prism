from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.config import settings


class UserRegisterRequest(BaseModel):
    email: EmailStr = Field(..., examples=["dev@example.com"])
    password: str = Field(..., min_length=8, max_length=128)
    full_name: str = Field(..., min_length=1, max_length=120)
    company: str | None = Field(default=None, max_length=120)
    job_title: str | None = Field(default=None, max_length=120)
    terms_accepted: bool
    terms_version: str = Field(..., max_length=32)

    @field_validator("terms_accepted")
    @classmethod
    def terms_must_be_accepted(cls, value: bool) -> bool:
        if not value:
            msg = "You must accept the terms of service"
            raise ValueError(msg)
        return value

    @field_validator("terms_version")
    @classmethod
    def terms_version_must_match(cls, value: str) -> str:
        if value != settings.terms_version:
            msg = "Terms version is outdated. Please refresh and accept the latest terms."
            raise ValueError(msg)
        return value


class UserLoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(..., min_length=1, max_length=128)


class TeamSummary(BaseModel):
    id: UUID
    name: str
    role: str


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    email: str
    full_name: str | None = None
    first_name: str | None = None
    last_name: str | None = None
    company: str | None = None
    job_title: str | None = None
    is_active: bool
    created_at: datetime
    terms_accepted_at: datetime | None = None
    terms_version: str | None = None
    must_change_password: bool = False
    team: TeamSummary | None = None


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(default="", max_length=128)
    new_password: str = Field(..., min_length=8, max_length=128)


class AuthResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int = Field(..., description="Access token lifetime in seconds")
    refresh_expires_at: datetime
    user: UserResponse


class RefreshRequest(BaseModel):
    refresh_token: str = Field(..., min_length=1)


class LogoutRequest(BaseModel):
    refresh_token: str | None = Field(default=None, min_length=1)


class SessionInfoResponse(BaseModel):
    session_id: str
    expires_in: int = Field(..., description="Remaining access token lifetime in seconds")
    refresh_expires_at: datetime


class ApiKeyIssueResponse(BaseModel):
    user_id: UUID
    api_key: str = Field(..., description="Plaintext key — shown once at issuance only")
    api_key_prefix: str
    message: str = "Store this key securely. It will not be shown again."
