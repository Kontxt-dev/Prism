from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.enums import TaskStatus
from app.db.models.task import Task
from app.schemas.intent import ParsedIntent


class TaskCreateRequest(BaseModel):
    raw_input: str = Field(..., min_length=1, max_length=32000)
    project_id: UUID | None = None


class TaskClarifyRequest(BaseModel):
    answers: dict[str, str] = Field(..., min_length=1, max_length=20)

    @field_validator("answers")
    @classmethod
    def validate_answer_keys(cls, value: dict[str, str]) -> dict[str, str]:
        for question in value:
            if not question.strip():
                raise ValueError("Clarification question keys cannot be empty")
        return value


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


class TaskDetailResponse(BaseModel):
    id: UUID
    user_id: UUID
    project_id: UUID | None
    session_id: UUID | None
    raw_input: str
    status: TaskStatus
    parsed_intent: ParsedIntent | None
    error_message: str | None
    created_at: datetime
    updated_at: datetime


def build_task_detail_response(task: Task) -> TaskDetailResponse:
    parsed_intent = None
    if task.intent_json is not None:
        parsed_intent = ParsedIntent.model_validate(task.intent_json)

    return TaskDetailResponse(
        id=task.id,
        user_id=task.user_id,
        project_id=task.project_id,
        session_id=task.session_id,
        raw_input=task.raw_input,
        status=TaskStatus(task.status),
        parsed_intent=parsed_intent,
        error_message=task.error_message,
        created_at=task.created_at,
        updated_at=task.updated_at,
    )
