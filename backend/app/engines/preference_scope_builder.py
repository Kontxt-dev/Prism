from app.core.enums import ApprovalMode, ExpertiseLevel, OutputStyle, ScopeMode
from app.core.scope_defaults import (
    DEFAULT_CHANGE_BUDGET,
    MODE_MAX_PROMPTS,
    output_format_for_mode,
)
from app.db.models.user import UserPreference
from app.schemas.context import UserPreferences
from app.schemas.scope_policy import ScopePolicy
from app.schemas.user_preference import ChangeBudget


def resolve_change_budget(preference: UserPreference) -> ChangeBudget:
    if preference.change_budget_json is None:
        return DEFAULT_CHANGE_BUDGET
    return ChangeBudget.model_validate(preference.change_budget_json)


def build_user_preferences_from_orm(preference: UserPreference) -> UserPreferences:
    return UserPreferences(
        output_style=OutputStyle(preference.output_style),
        expertise_level=ExpertiseLevel(preference.expertise_level),
        preferred_model=preference.preferred_model,
        domain_tags=list(preference.domain_tags or []),
        custom_constraints=preference.constraints,
        default_mode=ScopeMode(preference.default_mode),
        default_approval_mode=ApprovalMode(preference.default_approval_mode),
        change_budget=resolve_change_budget(preference),
    )


def build_scope_policy_from_preference(preference: UserPreference) -> ScopePolicy:
    mode = ScopeMode(preference.default_mode)
    change_budget = resolve_change_budget(preference)

    return ScopePolicy(
        mode=mode,
        change_budget=change_budget,
        architecture_changes=change_budget.architecture_changes,
        max_prompts=MODE_MAX_PROMPTS[mode],
        output_format=output_format_for_mode(mode),
    )
