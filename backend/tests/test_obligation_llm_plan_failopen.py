"""Hybrid obligation planner fail-open + schema query length."""

import pytest
from pydantic import ValidationError

from app.context.obligations import plan_obligations_heuristic, plan_obligations_hybrid
from app.schemas.extension import ExtensionContextRequest
from app.schemas.gpt import GPTContextRequest
from app.schemas.intelligence import AgentContextRequest


@pytest.mark.asyncio
async def test_obligation_llm_plan_failopen_when_disabled(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "retrieval_obligation_llm_plan_enabled", False)
    plan = await plan_obligations_hybrid(
        "How does revoke_token publish to redis then check_token on websocket?",
        query_class="feature",
    )
    heuristic = plan_obligations_heuristic(
        "How does revoke_token publish to redis then check_token on websocket?"
    )
    assert plan.source == "heuristic"
    assert len(plan.obligations) == len(heuristic.obligations)


@pytest.mark.asyncio
async def test_obligation_llm_plan_failopen_on_gateway_error(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "retrieval_obligation_llm_plan_enabled", True)

    class Boom:
        def is_configured(self) -> bool:
            return True

        async def complete(self, prompt: str) -> str:
            raise RuntimeError("llm down")

    monkeypatch.setattr(
        "app.infrastructure.llm_gateway.get_llm_gateway", lambda: Boom()
    )
    plan = await plan_obligations_hybrid(
        "Compare enforcement vs SDK check_policy ACTION_SCOPE_MAP",
        query_class="architecture",
    )
    assert plan.source == "heuristic"
    assert plan.obligations


def test_query_max_length_8000_accepted():
    long_q = "x" * 8000
    GPTContextRequest(query=long_q, project_name="p")
    ExtensionContextRequest(query=long_q, project_name="p")
    AgentContextRequest(query=long_q)


def test_query_max_length_8001_rejected():
    long_q = "x" * 8001
    with pytest.raises(ValidationError):
        GPTContextRequest(query=long_q, project_name="p")
