import pytest

from app.core.enums import OutputStyle
from app.db.models.pipeline import Feedback
from app.engines.preference_learning import analyze_feedback_patterns
from app.schemas.feedback import FeedbackSignal


def test_analyze_feedback_detects_domain_tags_and_learned_constraint():
    signal = FeedbackSignal(
        user_rating=3,
        user_edit="Please keep FastAPI changes minimal and add type hints.",
        was_accepted=False,
    )

    updates = analyze_feedback_patterns(OutputStyle.BALANCED, signal, [])

    assert "python" in updates.domain_tags_add
    assert "backend" in updates.domain_tags_add
    assert any("Learned from feedback:" in item for item in updates.constraints_append)


def test_analyze_feedback_nudges_style_concise_on_low_rating():
    signal = FeedbackSignal(user_rating=1, user_edit=None, was_accepted=False)

    updates = analyze_feedback_patterns(OutputStyle.DETAILED, signal, [])

    assert updates.output_style == OutputStyle.BALANCED


def test_analyze_feedback_detects_recurring_type_hint_pattern():
    recent = [
        Feedback(user_rating=2, user_edit="Add type hints to the service layer"),
        Feedback(user_rating=3, user_edit="Missing type hints again"),
    ]
    signal = FeedbackSignal(user_rating=2, user_edit="Still no type hints", was_accepted=False)

    updates = analyze_feedback_patterns(OutputStyle.BALANCED, signal, recent)

    assert "Prefer explicit type hints" in updates.constraints_append


def test_analyze_feedback_low_rating_pattern_forces_concise():
    recent = [
        Feedback(user_rating=2, user_edit="too verbose"),
        Feedback(user_rating=1, user_edit="shorter please"),
    ]
    signal = FeedbackSignal(user_rating=2, user_edit="brief response", was_accepted=False)

    updates = analyze_feedback_patterns(OutputStyle.DETAILED, signal, recent)

    assert updates.output_style == OutputStyle.CONCISE


def test_analyze_feedback_verbose_keywords_override_style():
    signal = FeedbackSignal(
        user_rating=4,
        user_edit="This output was too verbose, keep it concise next time.",
        was_accepted=True,
    )

    updates = analyze_feedback_patterns(OutputStyle.DETAILED, signal, [])

    assert updates.output_style == OutputStyle.CONCISE


def test_analyze_feedback_skips_when_no_signal():
    signal = FeedbackSignal()

    updates = analyze_feedback_patterns(OutputStyle.BALANCED, signal, [])

    assert updates.has_changes() is False
