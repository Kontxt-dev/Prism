"""Tests for structured query intent (classify-with-clarification)."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest

from app.intelligence.query_classify import QueryClass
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


def test_tell_me_about_clarifies() -> None:
    intent = plan_intent_heuristic("tell me about delete task", has_es_binding=True)
    assert intent.action == "clarify"
    assert intent.clarifying_question
    assert "runtime" in intent.clarifying_question.lower() or "implemented" in (
        intent.clarifying_question.lower()
    )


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


@pytest.mark.asyncio
async def test_assembler_clarify_skips_event_resolver(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.config import settings
    from app.context.assembler import ContextAssembler
    from app.intelligence.query_intent import QueryIntent
    from app.intelligence.services import QueryService

    query_service = MagicMock(spec=QueryService)
    query_service.search = AsyncMock(return_value=[{"hit_id": "should-not-run"}])
    query_service.pack_context = MagicMock()

    assembler = ContextAssembler(query_service=query_service, work_recall_factory=None)

    clarify_intent = QueryIntent(
        goal=IntentGoal.UNKNOWN,
        needs_code=True,
        needs_logs=False,
        needs_tickets=False,
        entities=(),
        time_hint=None,
        confidence=0.4,
        ambiguity="goal_underspecified",
        clarifying_question="Are you debugging or explaining delete?",
        action="clarify",
        source="heuristic",
        query_class=QueryClass.FEATURE,
    )

    async def fake_plan_intent(*args, **kwargs):
        return clarify_intent

    monkeypatch.setattr("app.intelligence.query_intent.plan_intent", fake_plan_intent)
    monkeypatch.setattr(settings, "intent_clarification_enabled", True)

    resolve_called = {"n": 0}

    async def fake_resolve(*args, **kwargs):
        resolve_called["n"] += 1
        return []

    monkeypatch.setattr(
        "app.work.recall.event_resolver.EventResolver.resolve",
        fake_resolve,
    )

    result = await assembler.assemble(
        user_id=uuid4(),
        project_id=uuid4(),
        query="tell me about delete",
        include_work=True,
        include_memory=False,
        db_session=MagicMock(),
        self_correct=False,
    )
    assert result.intent_action == "clarify"
    assert result.clarifying_question
    assert query_service.search.await_count == 0
    assert resolve_called["n"] == 0
    assert result.retrieval_trace.get("intent_action") == "clarify"
