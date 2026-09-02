"""Axis helpers used by question validation and prompt critic."""

from __future__ import annotations

from app.planning.critic import canonicalize_axis, closed_axes, unanswerable_by_user
from app.planning.ledger import new_ledger


def test_canonicalize_display_surface():
    assert canonicalize_axis("Where should notifications be shown?") == "display_surface"


def test_canonicalize_state_owner():
    assert canonicalize_axis("Which store owns sync metadata?") == "state_owner"


def test_canonicalize_respects_explicit_axis():
    assert canonicalize_axis("anything", explicit="persist") == "persist"


def test_closed_axes_from_answer_log():
    ledger = new_ledger("x")
    ledger.task_ledger["answer_log"] = [
        {"question_id": "D1", "option_id": "opt_A", "axis": "display_surface"},
        {"question_id": "D2", "option_id": "regenerate"},
    ]
    assert closed_axes(ledger) == {"display_surface"}


def test_unanswerable_by_user():
    assert unanswerable_by_user("rename internal identifier handle_fail")
    assert not unanswerable_by_user("Where should sync status appear?")
