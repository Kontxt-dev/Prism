import pytest

from app.core.enums import IntentDomain, OnboardingTaskType
from app.core.exceptions import ValidationError
from app.engines.clarification_merger import merge_clarification_answers
from app.schemas.intent import ParsedIntent


def _intent(**overrides) -> ParsedIntent:
    defaults = {
        "goal": "Add OAuth login support",
        "complexity": 3,
        "domain": IntentDomain.CODE,
        "task_type": OnboardingTaskType.FEATURE,
        "missing_info": [
            "Which auth provider should be used?",
            "What is the target deployment environment?",
        ],
        "sub_goals": ["Add login route", "Store refresh tokens"],
        "requires_codebase": True,
    }
    defaults.update(overrides)
    return ParsedIntent(**defaults)


def test_merge_clarification_answers_removes_answered_questions():
    updated = merge_clarification_answers(
        _intent(),
        {"Which auth provider should be used?": "Auth0"},
    )

    assert updated.missing_info == ["What is the target deployment environment?"]
    assert updated.clarifications == {"Which auth provider should be used?": "Auth0"}


def test_merge_clarification_answers_accumulates_existing_clarifications():
    intent = _intent(
        missing_info=["What is the target deployment environment?"],
        clarifications={"Which auth provider should be used?": "Auth0"},
    )

    updated = merge_clarification_answers(
        intent,
        {"What is the target deployment environment?": "Production AWS"},
    )

    assert updated.missing_info == []
    assert updated.clarifications == {
        "Which auth provider should be used?": "Auth0",
        "What is the target deployment environment?": "Production AWS",
    }


def test_merge_clarification_answers_rejects_unknown_question():
    with pytest.raises(ValidationError, match="Unknown clarification question"):
        merge_clarification_answers(_intent(), {"Which database engine?": "Postgres"})


def test_merge_clarification_answers_rejects_empty_answer():
    with pytest.raises(ValidationError, match="Answer cannot be empty"):
        merge_clarification_answers(
            _intent(),
            {"Which auth provider should be used?": "   "},
        )
