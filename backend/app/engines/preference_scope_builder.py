from app.core.enums import ApprovalMode, ExpertiseLevel, OutputStyle, ScopeMode
from app.db.models.user import UserPreference
from app.engines.effective_preference import (
    build_effective_preference_state,
    build_scope_policy_from_effective,
    build_user_preferences_from_effective,
)
from app.db.models.project_preference import ProjectPreference
from app.schemas.context import UserPreferences
from app.schemas.scope_policy import ScopePolicy


def build_user_preferences_from_orm(
    preference: UserPreference,
    *,
    project_preference: ProjectPreference | None = None,
) -> UserPreferences:
    state = build_effective_preference_state(
        preference,
        project_preference=project_preference,
        project_id=project_preference.project_id if project_preference else None,
    )
    return build_user_preferences_from_effective(state)


def build_scope_policy_from_preference(
    preference: UserPreference,
    *,
    project_preference: ProjectPreference | None = None,
) -> ScopePolicy:
    state = build_effective_preference_state(
        preference,
        project_preference=project_preference,
        project_id=project_preference.project_id if project_preference else None,
    )
    return build_scope_policy_from_effective(state)


def resolve_change_budget(preference: UserPreference, project: ProjectPreference | None = None):
    from app.engines.effective_preference import resolve_change_budget as _resolve

    return _resolve(preference, project)
