from uuid import uuid4

from app.core.enums import ApprovalMode, ExpertiseLevel, OutputStyle, ScopeMode
from app.core.scope_defaults import DEFAULT_CHANGE_BUDGET
from app.db.models.project_preference import ProjectPreference
from app.db.models.user import UserPreference
from app.engines.effective_preference import build_effective_preference_state, build_user_preferences_from_effective


def _user_preference(**overrides) -> UserPreference:
    defaults = {
        "user_id": uuid4(),
        "output_style": OutputStyle.BALANCED,
        "expertise_level": ExpertiseLevel.INTERMEDIATE,
        "domain_tags": ["feature"],
        "learned_domain_tags": ["python"],
        "constraints": "Prefer type hints.",
        "learned_constraints": "Prefer explicit type hints",
        "default_mode": ScopeMode.COMPANION,
        "default_approval_mode": ApprovalMode.STEP,
        "change_budget_json": DEFAULT_CHANGE_BUDGET.model_dump(mode="json"),
        "change_budget_version": 1,
        "auto_learn_preferences": False,
        "onboarding_skipped": False,
    }
    defaults.update(overrides)
    return UserPreference(**defaults)


def test_effective_preference_merges_manual_and_learned():
    state = build_effective_preference_state(_user_preference())
    layer3 = build_user_preferences_from_effective(state)

    assert layer3.domain_tags == ["feature", "python"]
    assert "Prefer type hints." in (layer3.custom_constraints or "")
    assert "Prefer explicit type hints" in (layer3.custom_constraints or "")
    assert layer3.manual_domain_tags == ["feature"]
    assert layer3.learned_domain_tags == ["python"]


def test_effective_preference_applies_project_overrides():
    project_id = uuid4()
    user = _user_preference()
    project = ProjectPreference(
        project_id=project_id,
        output_style=OutputStyle.STEP_BY_STEP.value,
        default_mode=ScopeMode.GREENFIELD.value,
        constraints="Follow project auth conventions.",
    )

    state = build_effective_preference_state(
        user,
        project_preference=project,
        project_id=project_id,
    )
    layer3 = build_user_preferences_from_effective(state)

    assert state.has_project_override is True
    assert layer3.output_style == OutputStyle.STEP_BY_STEP
    assert layer3.default_mode == ScopeMode.GREENFIELD
    assert layer3.manual_constraints == "Follow project auth conventions."
    assert "python" in layer3.domain_tags
