from uuid import uuid4

import pytest

from app.core.enums import (
    ApprovalMode,
    ExpertiseLevel,
    OutputFormat,
    OutputStyle,
    RefactorLevel,
    ScopeMode,
)
from app.core.scope_defaults import DEFAULT_CHANGE_BUDGET
from app.db.models.user import UserPreference
from app.engines.preference_scope_builder import (
    build_scope_policy_from_preference,
    build_user_preferences_from_orm,
)


def _preference(**overrides) -> UserPreference:
    defaults = {
        "user_id": uuid4(),
        "output_style": OutputStyle.BALANCED,
        "expertise_level": ExpertiseLevel.INTERMEDIATE,
        "preferred_model": None,
        "domain_tags": ["feature"],
        "constraints": "Prefer type hints.",
        "default_mode": ScopeMode.COMPANION,
        "default_approval_mode": ApprovalMode.STEP,
        "change_budget_json": DEFAULT_CHANGE_BUDGET.model_dump(mode="json"),
        "change_budget_version": 1,
    }
    defaults.update(overrides)
    return UserPreference(**defaults)


def test_build_user_preferences_from_orm_maps_stored_fields():
    preference = _preference()

    layer3 = build_user_preferences_from_orm(preference)

    assert layer3.output_style == OutputStyle.BALANCED
    assert layer3.domain_tags == ["feature"]
    assert layer3.custom_constraints == "Prefer type hints."
    assert layer3.change_budget.max_files_to_edit == 3


def test_build_scope_policy_from_preference_uses_default_mode():
    preference = _preference(default_mode=ScopeMode.INDEXED)

    policy = build_scope_policy_from_preference(preference)

    assert policy.mode == ScopeMode.INDEXED
    assert policy.max_prompts == 5
    assert policy.output_format == OutputFormat.CURSOR_SCOPED


def test_build_scope_policy_greenfield_uses_full_execution():
    preference = _preference(
        default_mode=ScopeMode.GREENFIELD,
        change_budget_json={
            "max_files_to_edit": 8,
            "max_new_files": 3,
            "refactor_level": RefactorLevel.FULL,
            "must_follow_existing": False,
            "architecture_changes": True,
        },
    )

    policy = build_scope_policy_from_preference(preference)

    assert policy.mode == ScopeMode.GREENFIELD
    assert policy.max_prompts == 8
    assert policy.output_format == OutputFormat.FULL_EXECUTION
    assert policy.architecture_changes is True


def test_build_scope_policy_falls_back_to_default_budget_when_missing():
    preference = _preference(change_budget_json=None)

    policy = build_scope_policy_from_preference(preference)

    assert policy.change_budget == DEFAULT_CHANGE_BUDGET
