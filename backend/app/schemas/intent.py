from pydantic import BaseModel, Field

from app.core.enums import IntentDomain, OnboardingTaskType


class ParsedIntent(BaseModel):
    """Structured output from the Intent Parser (F05). Stored on tasks.intent_json."""

    goal: str = Field(..., min_length=1, max_length=2000)
    complexity: int = Field(..., ge=1, le=5)
    domain: IntentDomain
    task_type: OnboardingTaskType
    missing_info: list[str] = Field(default_factory=list)
    sub_goals: list[str] = Field(default_factory=list)
    suggested_model: str | None = Field(default=None, max_length=64)
    requires_codebase: bool = False
    clarifications: dict[str, str] = Field(default_factory=dict)
