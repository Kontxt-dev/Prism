from uuid import UUID

from pydantic import BaseModel, EmailStr, Field

from app.schemas.user import TeamSummary, UserResponse


class TeamCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)


class TeamMemberCreateRequest(BaseModel):
    first_name: str = Field(..., min_length=1, max_length=80)
    last_name: str = Field(..., min_length=1, max_length=80)
    email: EmailStr
    password: str = Field(..., min_length=8, max_length=128)
    role: str = Field(..., pattern="^(admin|member|viewer)$")


class TeamMemberRoleUpdate(BaseModel):
    role: str = Field(..., pattern="^(owner|admin|member|viewer)$")


class TeamMemberResponse(UserResponse):
    role: str


class TeamResponse(BaseModel):
    id: UUID
    name: str
    role: str
    members: list[TeamMemberResponse] = []
