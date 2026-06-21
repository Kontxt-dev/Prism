from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.core.enums import TaskStatus


class TaskCreateRequest(BaseModel):
    raw_input: str = Field(..., min_length=1, max_length=32000)
    project_id: UUID | None = None


class TaskResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    user_id: UUID
    project_id: UUID | None
    session_id: UUID | None
    raw_input: str
    status: TaskStatus
    intent_json: dict | None
    error_message: str | None
    created_at: datetime
    updated_at: datetime
