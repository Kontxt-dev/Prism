"""Fail-closed planning loop behavior."""

from __future__ import annotations

from uuid import uuid4

import pytest

from app.planning.ledger import new_ledger
from app.planning.planning_loop import PlanningOrchestrator
from app.planning.planning_reasoner import ReasonerResult
from app.planning.status import STATUS_FAILED
from tests.test_planning_loop import FakeAssembler, _seed_hits


@pytest.mark.asyncio
async def test_gate_failure_fail_closed(monkeypatch):
    monkeypatch.setattr("app.config.settings.planning_inner_max_rounds", 1)
    monkeypatch.setattr("app.config.settings.planning_fail_closed", True)

    async def mock_run(self, ledger, **kwargs):
        from app.planning.planning_reasoner import _apply_change_set_draft

        _apply_change_set_draft(
            ledger,
            {"modify": [{"path": "backend/app/index/worker.py"}]},
            {"backend/app/index/worker.py"},
        )
        return ReasonerResult(confidence=0.9, assemble_confidence=0.9)

    monkeypatch.setattr("app.planning.planning_reasoner.PlanningReasoner.run", mock_run)
    monkeypatch.setattr(
        "app.planning.planning_loop.evaluate_pre_compose_gates",
        lambda *a, **k: (False, ["create missing pattern_from: src/new.py"]),
    )

    orch = PlanningOrchestrator(assembler=FakeAssembler(_seed_hits()), gateway=None)
    result = await orch.run_from_draft(
        user_id=uuid4(),
        project_id=uuid4(),
        draft="add feature module",
    )
    assert result.ledger.status == STATUS_FAILED
    assert result.gate_failures
