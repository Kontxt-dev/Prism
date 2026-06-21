import pytest
from pydantic import ValidationError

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
from app.engines.onboarding_mapper import map_onboarding_answers
from app.schemas.onboarding import OnboardingAnswersRequest


def test_map_existing_code_minimal_carefulness_to_companion_policy():
    mapping = map_onboarding_answers(
        OnboardingAnswersRequest(
            task_type=OnboardingTaskType.FEATURE,
            existing_code=ExistingCodeContext.CURSOR,
            carefulness=CarefulnessLevel.MINIMAL,
        )
    )

    assert mapping.scope_policy.mode == ScopeMode.COMPANION
    assert mapping.scope_policy.max_prompts == 3
    assert mapping.scope_policy.output_format == OutputFormat.CURSOR_SCOPED
    assert mapping.scope_policy.change_budget.max_files_to_edit == 3
    assert mapping.scope_policy.architecture_changes is False
    assert mapping.preferences.default_mode == ScopeMode.COMPANION
    assert mapping.preferences.default_approval_mode == ApprovalMode.STEP
    assert mapping.preferences.output_style == OutputStyle.BALANCED


def test_map_no_existing_code_to_greenfield_policy():
    mapping = map_onboarding_answers(
        OnboardingAnswersRequest(
            task_type=OnboardingTaskType.GREENFIELD,
            existing_code=ExistingCodeContext.NONE,
            carefulness=CarefulnessLevel.NORMAL,
        )
    )

    assert mapping.scope_policy.mode == ScopeMode.GREENFIELD
    assert mapping.scope_policy.output_format == OutputFormat.FULL_EXECUTION
    assert mapping.scope_policy.max_prompts == 8
    assert mapping.scope_policy.change_budget.max_new_files == 1
    assert mapping.preferences.output_style == OutputStyle.STEP_BY_STEP


def test_map_project_connection_to_indexed_policy():
    mapping = map_onboarding_answers(
        OnboardingAnswersRequest(
            task_type=OnboardingTaskType.IMPROVE,
            existing_code=ExistingCodeContext.ELSEWHERE,
            carefulness=CarefulnessLevel.NORMAL,
            project_connection=ProjectConnectionChoice.BRIDGE,
        )
    )

    assert mapping.scope_policy.mode == ScopeMode.INDEXED
    assert mapping.scope_policy.max_prompts == 5
    assert mapping.preferences.expertise_level == ExpertiseLevel.INTERMEDIATE
    assert mapping.preferences.domain_tags == ["improve"]


def test_map_refactor_ok_increases_budget_and_full_approval():
    mapping = map_onboarding_answers(
        OnboardingAnswersRequest(
            task_type=OnboardingTaskType.IMPROVE,
            existing_code=ExistingCodeContext.CURSOR,
            carefulness=CarefulnessLevel.REFACTOR_OK,
        )
    )

    budget = mapping.scope_policy.change_budget
    assert budget.max_files_to_edit == 10
    assert budget.refactor_level == RefactorLevel.FULL
    assert budget.architecture_changes is True
    assert mapping.preferences.default_approval_mode == ApprovalMode.FULL
    assert mapping.preferences.expertise_level == ExpertiseLevel.SENIOR


def test_map_fix_task_tightens_file_budget():
    mapping = map_onboarding_answers(
        OnboardingAnswersRequest(
            task_type=OnboardingTaskType.FIX,
            existing_code=ExistingCodeContext.CURSOR,
            carefulness=CarefulnessLevel.NORMAL,
        )
    )

    assert mapping.scope_policy.change_budget.max_files_to_edit == 2
    assert mapping.preferences.output_style == OutputStyle.CONCISE


@pytest.mark.parametrize("invalid_value", ["verbose", "huge"])
def test_onboarding_request_rejects_invalid_task_type(invalid_value: str):
    with pytest.raises(ValidationError):
        OnboardingAnswersRequest.model_validate(
            {
                "task_type": invalid_value,
                "existing_code": "cursor",
                "carefulness": "minimal",
            }
        )
