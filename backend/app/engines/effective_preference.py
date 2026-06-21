from dataclasses import dataclass
from uuid import UUID

from app.core.enums import ApprovalMode, ExpertiseLevel, OutputStyle, ScopeMode
from app.core.preference_presets import MAX_MERGED_DOMAIN_TAGS
from app.core.scope_defaults import (
    CHANGE_BUDGET_VERSION,
    DEFAULT_CHANGE_BUDGET,
    MODE_MAX_PROMPTS,
    output_format_for_mode,
)
from app.db.models.project_preference import ProjectPreference
from app.db.models.user import UserPreference
from app.schemas.context import UserPreferences
from app.schemas.scope_policy import ScopePolicy
from app.schemas.change_budget import ChangeBudget


@dataclass(frozen=True)
class EffectivePreferenceState:
    user_id: UUID
    output_style: OutputStyle
    expertise_level: ExpertiseLevel
    preferred_model: str | None
    manual_domain_tags: list[str]
    learned_domain_tags: list[str]
    effective_domain_tags: list[str]
    manual_constraints: str | None
    learned_constraints: str | None
    effective_constraints: str | None
    default_mode: ScopeMode
    default_approval_mode: ApprovalMode
    change_budget: ChangeBudget
    change_budget_version: int
    auto_learn_preferences: bool
    onboarding_completed_at: object
    onboarding_skipped: bool
    active_preset: str | None
    project_id: UUID | None = None
    has_project_override: bool = False


def resolve_change_budget(preference: UserPreference, project: ProjectPreference | None = None) -> ChangeBudget:
    raw = None
    version = preference.change_budget_version or CHANGE_BUDGET_VERSION

    if project is not None and project.change_budget_json is not None:
        raw = project.change_budget_json
    elif preference.change_budget_json is not None:
        raw = preference.change_budget_json

    if raw is None:
        return DEFAULT_CHANGE_BUDGET

    if version < CHANGE_BUDGET_VERSION:
        raw = {**DEFAULT_CHANGE_BUDGET.model_dump(mode="json"), **raw}

    return ChangeBudget.model_validate(raw)


def _merge_constraints(manual: str | None, learned: str | None) -> str | None:
    parts: list[str] = []
    if manual and manual.strip():
        parts.append(manual.strip())
    if learned and learned.strip():
        parts.append(learned.strip())
    if not parts:
        return None
    return "\n".join(parts)


def _merge_domain_tags(manual: list[str], learned: list[str]) -> list[str]:
    return list(dict.fromkeys([*manual, *learned]))[:MAX_MERGED_DOMAIN_TAGS]


def build_effective_preference_state(
    preference: UserPreference,
    *,
    project_preference: ProjectPreference | None = None,
    project_id: UUID | None = None,
) -> EffectivePreferenceState:
    manual_domain_tags = list(preference.domain_tags or [])
    learned_domain_tags = list(preference.learned_domain_tags or [])

    output_style = OutputStyle(preference.output_style)
    default_mode = ScopeMode(preference.default_mode)
    default_approval_mode = ApprovalMode(preference.default_approval_mode)

    if project_preference is not None:
        if project_preference.output_style is not None:
            output_style = OutputStyle(project_preference.output_style)
        if project_preference.default_mode is not None:
            default_mode = ScopeMode(project_preference.default_mode)
        if project_preference.default_approval_mode is not None:
            default_approval_mode = ApprovalMode(project_preference.default_approval_mode)

    manual_constraints = preference.constraints
    if project_preference is not None and project_preference.constraints is not None:
        manual_constraints = project_preference.constraints

    learned_constraints = preference.learned_constraints

    return EffectivePreferenceState(
        user_id=preference.user_id,
        output_style=output_style,
        expertise_level=ExpertiseLevel(preference.expertise_level),
        preferred_model=preference.preferred_model,
        manual_domain_tags=manual_domain_tags,
        learned_domain_tags=learned_domain_tags,
        effective_domain_tags=_merge_domain_tags(manual_domain_tags, learned_domain_tags),
        manual_constraints=manual_constraints,
        learned_constraints=learned_constraints,
        effective_constraints=_merge_constraints(manual_constraints, learned_constraints),
        default_mode=default_mode,
        default_approval_mode=default_approval_mode,
        change_budget=resolve_change_budget(preference, project_preference),
        change_budget_version=preference.change_budget_version,
        auto_learn_preferences=preference.auto_learn_preferences,
        onboarding_completed_at=preference.onboarding_completed_at,
        onboarding_skipped=preference.onboarding_skipped,
        active_preset=preference.active_preset,
        project_id=project_id,
        has_project_override=project_preference is not None,
    )


def build_user_preferences_from_effective(state: EffectivePreferenceState) -> UserPreferences:
    return UserPreferences(
        output_style=state.output_style,
        expertise_level=state.expertise_level,
        preferred_model=state.preferred_model,
        domain_tags=state.effective_domain_tags,
        custom_constraints=state.effective_constraints,
        manual_domain_tags=state.manual_domain_tags,
        learned_domain_tags=state.learned_domain_tags,
        manual_constraints=state.manual_constraints,
        learned_constraints=state.learned_constraints,
        default_mode=state.default_mode,
        default_approval_mode=state.default_approval_mode,
        change_budget=state.change_budget,
    )


def build_scope_policy_from_effective(state: EffectivePreferenceState) -> ScopePolicy:
    return ScopePolicy(
        mode=state.default_mode,
        change_budget=state.change_budget,
        architecture_changes=state.change_budget.architecture_changes,
        max_prompts=MODE_MAX_PROMPTS[state.default_mode],
        output_format=output_format_for_mode(state.default_mode),
    )


def build_preference_snapshot(state: EffectivePreferenceState) -> dict:
    return {
        "user_id": str(state.user_id),
        "project_id": str(state.project_id) if state.project_id else None,
        "has_project_override": state.has_project_override,
        "output_style": state.output_style.value,
        "expertise_level": state.expertise_level.value,
        "preferred_model": state.preferred_model,
        "manual_domain_tags": state.manual_domain_tags,
        "learned_domain_tags": state.learned_domain_tags,
        "effective_domain_tags": state.effective_domain_tags,
        "manual_constraints": state.manual_constraints,
        "learned_constraints": state.learned_constraints,
        "effective_constraints": state.effective_constraints,
        "default_mode": state.default_mode.value,
        "default_approval_mode": state.default_approval_mode.value,
        "change_budget": state.change_budget.model_dump(mode="json"),
        "change_budget_version": state.change_budget_version,
        "auto_learn_preferences": state.auto_learn_preferences,
        "active_preset": state.active_preset,
    }
