"""Orchestrator + change-plan grounding tests."""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.control.change_plan import ground_change_plan
from app.control.orchestrator import compose_execution_contract, retrieval_mode_for
from app.schemas.execution_spec import ExecutionSpec
from app.schemas.task_intent import TaskIntent, TaskKind


def test_grounding_rejects_invented_modify() -> None:
    spec = ExecutionSpec(
        modify=["backend/app/control/intent.py", "backend/app/does_not_exist_xyz.py"],
        create=[],
        max_files=4,
    )
    pack = {
        "primary_evidence": [{"file_path": "backend/app/control/intent.py"}],
    }
    grounded, warnings = ground_change_plan(spec, pack=pack)
    assert "backend/app/control/intent.py" in grounded.modify
    assert "backend/app/does_not_exist_xyz.py" not in grounded.modify
    assert any("Rejected invented" in w for w in warnings)


def test_retrieval_mode_branches() -> None:
    assert retrieval_mode_for(TaskIntent(kind=TaskKind.FIX)) == "exact"
    assert retrieval_mode_for(TaskIntent(kind=TaskKind.IMPLEMENT_NEW)) == "anchors"
    assert retrieval_mode_for(TaskIntent(kind=TaskKind.EXPLAIN)) == "map"


@pytest.mark.asyncio
async def test_compose_execution_contract_shapes() -> None:
    assembled = SimpleNamespace(
        pack={
            "repository_map": [{"file_path": "a.py"}],
            "primary_evidence": [{"file_path": "a.py", "chunk_text": "x"}],
        },
        confidence=0.7,
    )
    out = await compose_execution_contract(
        query="Where is assemble defined?",
        assembled=assembled,
        llm=None,
        project_name="Prism",
    )
    assert out["contract_kind"] in {"locate", "fix", "implement_new", "docs", "chore"}
    assert "formatted_prompt" in out
    assert "intent" in out
    assert "spec" in out
    assert "LOCALIZE" in out["formatted_prompt"] or "MAP" in out["formatted_prompt"]


@pytest.mark.asyncio
async def test_implement_compose_nonempty_create() -> None:
    assembled = SimpleNamespace(
        pack={
            "repository_map": [{"file_path": "backend/token_service/app/api/router.py"}],
            "primary_evidence": [
                {
                    "file_path": "backend/token_service/app/services/billing_service.py",
                    "chunk_text": "class BillingService",
                }
            ],
        },
        confidence=0.6,
    )
    out = await compose_execution_contract(
        query="Add Slack webhook alerts for security events",
        assembled=assembled,
        llm=None,
        project_name="Alloist",
        contract_profile="heavy_architect",
        indexed_paths={
            "backend/token_service/app/services/billing_service.py",
            "backend/token_service/app/api/router.py",
        },
    )
    assert out["create_count"] >= 1
    assert out["spec"]["create"]
    assert "APPROACH" in out["formatted_prompt"]
    assert out["contract_profile"] == "heavy_architect"
