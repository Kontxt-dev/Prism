"""Mode-aware retrieval knobs tests."""

from __future__ import annotations

from app.intelligence.query_planner import knobs_for_task_intent, plan_retrieval_for_intent
from app.control.orchestrator import retrieval_mode_for
from app.schemas.task_intent import TaskIntent, TaskKind


def test_locate_knobs_skip_dense_listwise() -> None:
    knobs = knobs_for_task_intent(task_kind="locate", blast_radius="tiny")
    assert "dense" in knobs.disabled_channels
    assert knobs.skip_listwise
    assert knobs.max_obligation_searches <= 2
    assert not knobs.run_anchor_expansions


def test_implement_knobs_force_graph_map() -> None:
    knobs = knobs_for_task_intent(task_kind="implement_new", blast_radius="medium")
    assert knobs.force_graph and knobs.force_map
    assert knobs.run_anchor_expansions


def test_plan_retrieval_for_intent_locate() -> None:
    plan, knobs = plan_retrieval_for_intent(
        "Where is ContextAssembler?",
        task_kind="locate",
        blast_radius="tiny",
        retrieval_mode="exact",
    )
    assert "dense" not in plan.channels or not plan.run_dense
    assert knobs.pack_token_budget is not None
    assert knobs.pack_token_budget <= 4000


def test_retrieval_mode_for_kinds() -> None:
    assert retrieval_mode_for(TaskIntent(kind=TaskKind.LOCATE)) == "exact"
    assert retrieval_mode_for(TaskIntent(kind=TaskKind.FIX)) == "exact"
    assert retrieval_mode_for(TaskIntent(kind=TaskKind.EXPLAIN)) == "map"
    assert retrieval_mode_for(TaskIntent(kind=TaskKind.IMPLEMENT_NEW)) == "anchors"
