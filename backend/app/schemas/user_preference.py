from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.core.enums import ApprovalMode, ExpertiseLevel, OutputStyle, RefactorLevel, ScopeMode


class ChangeBudget(BaseModel):
    max_files_to_edit: int = Field(..., ge=1, le=50)
    max_new_files: int = Field(..., ge=0, le=20)
    refactor_level: RefactorLevel
    must_follow_existing: bool = True
    architecture_changes: bool = False


class UserPreferenceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: UUID
    output_style: OutputStyle
    expertise_level: ExpertiseLevel
    preferred_model: str | None
    domain_tags: list[str]
    constraints: str | None
    default_mode: ScopeMode
    default_approval_mode: ApprovalMode
    change_budget: ChangeBudget | None
    created_at: datetime
    updated_at: datetime


class UserPreferenceUpdateRequest(BaseModel):
    output_style: OutputStyle | None = None
    expertise_level: ExpertiseLevel | None = None
    preferred_model: str | None = Field(default=None, max_length=64)
    domain_tags: list[str] | None = None
    constraints: str | None = Field(default=None, max_length=4000)
    default_mode: ScopeMode | None = None
    default_approval_mode: ApprovalMode | None = None
    change_budget: ChangeBudget | None = None


def build_user_preference_response(preference) -> UserPreferenceResponse:
    change_budget = None
    if preference.change_budget_json is not None:
        change_budget = ChangeBudget.model_validate(preference.change_budget_json)

    return UserPreferenceResponse(
        user_id=preference.user_id,
        output_style=OutputStyle(preference.output_style),
        expertise_level=ExpertiseLevel(preference.expertise_level),
        preferred_model=preference.preferred_model,
        domain_tags=list(preference.domain_tags or []),
        constraints=preference.constraints,
        default_mode=ScopeMode(preference.default_mode),
        default_approval_mode=ApprovalMode(preference.default_approval_mode),
        change_budget=change_budget,
        created_at=preference.created_at,
        updated_at=preference.updated_at,
    )
