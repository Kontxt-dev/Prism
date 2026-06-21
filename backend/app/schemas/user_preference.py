from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.core.enums import ApprovalMode, ExpertiseLevel, OutputStyle, ScopeMode
from app.schemas.change_budget import ChangeBudget
from app.schemas.context import UserPreferences
from app.schemas.scope_policy import ScopePolicy


class UserPreferenceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: UUID
    output_style: OutputStyle
    expertise_level: ExpertiseLevel
    preferred_model: str | None
    domain_tags: list[str]
    learned_domain_tags: list[str]
    constraints: str | None
    learned_constraints: str | None
    default_mode: ScopeMode
    default_approval_mode: ApprovalMode
    change_budget: ChangeBudget | None
    auto_learn_preferences: bool
    change_budget_version: int
    onboarding_completed_at: datetime | None
    onboarding_skipped: bool
    active_preset: str | None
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
    auto_learn_preferences: bool | None = None


class LearningSettingsUpdateRequest(BaseModel):
    auto_learn_preferences: bool


class PolicyPreviewResponse(BaseModel):
    preferences: UserPreferences
    scope_policy: ScopePolicy
    onboarding_completed: bool
    onboarding_skipped: bool
    active_preset: str | None
    has_project_override: bool = False


class PreferencePresetResponse(BaseModel):
    id: str
    label: str
    description: str


class PreferenceAuditEntryResponse(BaseModel):
    id: UUID
    source: str
    changed_fields: dict
    project_id: UUID | None
    created_at: datetime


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
        learned_domain_tags=list(preference.learned_domain_tags or []),
        constraints=preference.constraints,
        learned_constraints=preference.learned_constraints,
        default_mode=ScopeMode(preference.default_mode),
        default_approval_mode=ApprovalMode(preference.default_approval_mode),
        change_budget=change_budget,
        auto_learn_preferences=preference.auto_learn_preferences,
        change_budget_version=preference.change_budget_version,
        onboarding_completed_at=preference.onboarding_completed_at,
        onboarding_skipped=preference.onboarding_skipped,
        active_preset=preference.active_preset,
        created_at=preference.created_at,
        updated_at=preference.updated_at,
    )


