from dataclasses import dataclass

from app.core.enums import (
    ApprovalMode,
    CarefulnessLevel,
    ExistingCodeContext,
    ExpertiseLevel,
    OnboardingTaskType,
    OutputFormat,
    OutputStyle,
    ProjectConnectionChoice,
    RefactorLevel,
    ScopeMode,
)
from app.schemas.onboarding import OnboardingAnswersRequest
from app.schemas.scope_policy import ScopePolicy
from app.schemas.user_preference import ChangeBudget, UserPreferenceUpdateRequest


@dataclass(frozen=True)
class OnboardingPreferenceMapping:
    preferences: UserPreferenceUpdateRequest
    scope_policy: ScopePolicy


_CAREFULNESS_BUDGETS: dict[CarefulnessLevel, ChangeBudget] = {
    CarefulnessLevel.MINIMAL: ChangeBudget(
        max_files_to_edit=3,
        max_new_files=0,
        refactor_level=RefactorLevel.NONE,
        must_follow_existing=True,
        architecture_changes=False,
    ),
    CarefulnessLevel.NORMAL: ChangeBudget(
        max_files_to_edit=5,
        max_new_files=1,
        refactor_level=RefactorLevel.LIGHT,
        must_follow_existing=True,
        architecture_changes=False,
    ),
    CarefulnessLevel.REFACTOR_OK: ChangeBudget(
        max_files_to_edit=10,
        max_new_files=3,
        refactor_level=RefactorLevel.FULL,
        must_follow_existing=False,
        architecture_changes=True,
    ),
}

_MODE_MAX_PROMPTS: dict[ScopeMode, int] = {
    ScopeMode.COMPANION: 3,
    ScopeMode.INDEXED: 5,
    ScopeMode.GREENFIELD: 8,
}

_TASK_OUTPUT_STYLE: dict[OnboardingTaskType, OutputStyle] = {
    OnboardingTaskType.FIX: OutputStyle.CONCISE,
    OnboardingTaskType.FEATURE: OutputStyle.BALANCED,
    OnboardingTaskType.IMPROVE: OutputStyle.DETAILED,
    OnboardingTaskType.GREENFIELD: OutputStyle.STEP_BY_STEP,
}


def _resolve_mode(
    existing_code: ExistingCodeContext,
    project_connection: ProjectConnectionChoice,
    task_type: OnboardingTaskType,
) -> ScopeMode:
    if project_connection in {ProjectConnectionChoice.BRIDGE, ProjectConnectionChoice.MANUAL}:
        return ScopeMode.INDEXED
    if existing_code == ExistingCodeContext.NONE or task_type == OnboardingTaskType.GREENFIELD:
        return ScopeMode.GREENFIELD
    return ScopeMode.COMPANION


def _resolve_approval_mode(carefulness: CarefulnessLevel) -> ApprovalMode:
    if carefulness == CarefulnessLevel.REFACTOR_OK:
        return ApprovalMode.FULL
    return ApprovalMode.STEP


def _resolve_expertise_level(carefulness: CarefulnessLevel) -> ExpertiseLevel:
    if carefulness == CarefulnessLevel.REFACTOR_OK:
        return ExpertiseLevel.SENIOR
    if carefulness == CarefulnessLevel.MINIMAL:
        return ExpertiseLevel.BEGINNER
    return ExpertiseLevel.INTERMEDIATE


def _adjust_budget_for_task_type(
    budget: ChangeBudget,
    task_type: OnboardingTaskType,
) -> ChangeBudget:
    if task_type != OnboardingTaskType.FIX:
        return budget

    return budget.model_copy(
        update={"max_files_to_edit": min(budget.max_files_to_edit, 2)},
    )


def _build_constraints(answers: OnboardingAnswersRequest) -> str:
    return (
        "Onboarding policy: "
        f"{answers.task_type.value} task, "
        f"{answers.existing_code.value} codebase, "
        f"{answers.carefulness.value} change level."
    )


def map_onboarding_answers(answers: OnboardingAnswersRequest) -> OnboardingPreferenceMapping:
    mode = _resolve_mode(answers.existing_code, answers.project_connection, answers.task_type)
    change_budget = _adjust_budget_for_task_type(
        _CAREFULNESS_BUDGETS[answers.carefulness],
        answers.task_type,
    )
    output_format = (
        OutputFormat.FULL_EXECUTION
        if mode == ScopeMode.GREENFIELD
        else OutputFormat.CURSOR_SCOPED
    )

    scope_policy = ScopePolicy(
        mode=mode,
        change_budget=change_budget,
        architecture_changes=change_budget.architecture_changes,
        max_prompts=_MODE_MAX_PROMPTS[mode],
        output_format=output_format,
    )

    preferences = UserPreferenceUpdateRequest(
        output_style=_TASK_OUTPUT_STYLE[answers.task_type],
        expertise_level=_resolve_expertise_level(answers.carefulness),
        domain_tags=[answers.task_type.value],
        constraints=_build_constraints(answers),
        default_mode=mode,
        default_approval_mode=_resolve_approval_mode(answers.carefulness),
        change_budget=change_budget,
    )

    return OnboardingPreferenceMapping(preferences=preferences, scope_policy=scope_policy)
