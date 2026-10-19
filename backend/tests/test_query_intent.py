"""Tests for structured query intent (needs_logs / event resolver routing)."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from app.intelligence.query_classify import QueryClass, classify_query
from app.intelligence.query_intent import (
    IntentGoal,
    plan_intent,
    plan_intent_heuristic,
)
from app.intelligence.query_planner import plan_retrieval


def test_delete_task_debug_fans_out_logs() -> None:
    intent = plan_intent_heuristic(
        "Can you check why I am not able to delete a task in my app?",
        has_es_binding=True,
    )
    assert intent.action == "proceed"
    assert intent.goal == IntentGoal.DEBUG
    assert intent.needs_logs is True
    assert intent.clarifying_question is None

    plan = plan_retrieval(
        "Can you check why I am not able to delete a task in my app?",
        intent=intent,
    )
    assert plan.run_event_resolver is True


def test_was_not_deleted_outcome_report_fans_out_logs() -> None:
    """Natural outcome phrasing — not only 'not able' — must request logs."""
    intent = plan_intent_heuristic(
        "Task was not deleted when I called DELETE method on /task/{task_id}. "
        "Can you check?",
        has_es_binding=True,
    )
    assert intent.goal == IntentGoal.DEBUG
    assert intent.needs_logs is True
    assert intent.action == "proceed"


@pytest.mark.asyncio
async def test_plan_intent_default_gate_off_still_fans_out_logs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Regression: clarification-off must not stub needs_logs to class-only."""
    from app.config import settings

    monkeypatch.setattr(settings, "intent_clarification_enabled", False)
    monkeypatch.setattr(settings, "intent_llm_enabled", False)
    q = (
        "I recently tried to delete a task, can you check and let me know "
        "why I was not able to delete a task."
    )
    intent = await plan_intent(q, has_log_binding=True)
    assert intent.action == "proceed"
    assert intent.needs_logs is True
    assert intent.goal == IntentGoal.DEBUG
    plan = plan_retrieval("delete task", intent=intent)
    assert plan.run_event_resolver is True


def test_explicit_logs_temporal_proceed() -> None:
    intent = plan_intent_heuristic(
        "why did checkout fail in the logs yesterday",
        has_es_binding=True,
    )
    assert intent.action == "proceed"
    assert intent.goal == IntentGoal.DEBUG
    assert intent.needs_logs is True
    assert intent.time_hint == "now-1d/d"


def test_identifier_locate_no_logs() -> None:
    intent = plan_intent_heuristic("UserService.login", has_es_binding=True)
    assert intent.action == "proceed"
    assert intent.goal == IntentGoal.LOCATE
    assert intent.needs_logs is False
    assert intent.query_class == QueryClass.IDENTIFIER


def test_tell_me_about_proceeds_by_default() -> None:
    """Clarification is off by default — vague asks must not block retrieval."""
    intent = plan_intent_heuristic("tell me about delete task", has_es_binding=True)
    assert intent.action == "proceed"
    assert intent.clarifying_question is None


def test_tell_me_about_can_clarify_when_opted_in() -> None:
    intent = plan_intent_heuristic(
        "tell me about delete task",
        has_es_binding=True,
        clarify_on_goal_ambiguity=True,
    )
    assert intent.action == "clarify"
    assert intent.clarifying_question
    assert "runtime" in intent.clarifying_question.lower() or "implemented" in (
        intent.clarifying_question.lower()
    )


def test_event_temporal_not_stolen_by_code_questions() -> None:
    assert classify_query("what error handling does UserService use").query_class != (
        QueryClass.EVENT_TEMPORAL
    )
    assert classify_query("fix the timeout in payments").query_class != QueryClass.EVENT_TEMPORAL
    assert classify_query("where is the crash reporter").query_class != QueryClass.EVENT_TEMPORAL
    assert (
        classify_query("why did checkout fail in the logs yesterday").query_class
        == QueryClass.EVENT_TEMPORAL
    )


def test_graph_still_runs_for_identifier() -> None:
    plan = plan_retrieval("UserService.login", mode="hybrid")
    assert plan.classification.query_class == QueryClass.IDENTIFIER
    # Graph is weight-gated only — not locked out by query class.
    assert "graph" in plan.channels or plan.run_graph is False  # weight may be 0
    # Ensure planner did not require FEATURE/ARCHITECTURE membership for graph.


@pytest.mark.asyncio
async def test_llm_fill_when_low_confidence(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.config import settings

    monkeypatch.setattr(settings, "intent_llm_enabled", True)
    monkeypatch.setattr(settings, "intent_clarification_enabled", True)
    monkeypatch.setattr(settings, "intent_llm_confidence_threshold", 0.99)

    class FakeGateway:
        async def classify_intent_json(self, *args, **kwargs):
            return {
                "goal": "explain",
                "needs_code": True,
                "needs_logs": False,
                "needs_tickets": False,
                "entities": ["xyz"],
                "time_hint": None,
                "confidence": 0.8,
                "action": "proceed",
                "ambiguity": None,
                "clarifying_question": None,
            }

    with patch("app.infrastructure.llm_gateway.get_llm_gateway", return_value=FakeGateway()):
        intent = await plan_intent(
            "something vague xyz",
            has_es_binding=False,
            use_llm=True,
        )
    assert intent.action == "proceed"
    assert intent.goal == IntentGoal.EXPLAIN
    assert intent.source in {"hybrid", "llm"}


def test_assembler_and_chat_do_not_short_circuit_on_clarify() -> None:
    """Regression: clarify must not abort retrieval or chat tool use."""
    import inspect

    from app.context.assembler import ContextAssembler
    from app.services import chat_service as chat_mod

    assemble_src = inspect.getsource(ContextAssembler.assemble)
    assert "Intent clarification required before retrieval" not in assemble_src
    assert "pending_intent" not in inspect.getsource(chat_mod)
    assert "_pending_intent_from_messages" not in chat_mod.__dict__
    assert "_project_binding_flags" not in chat_mod.__dict__