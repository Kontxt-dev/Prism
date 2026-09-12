"""Retrieval planner: every hybrid query may iterate and use all channels."""

from __future__ import annotations

from app.intelligence.query_planner import plan_retrieval


def test_identifier_allows_iterative():
    plan = plan_retrieval("AuthService.login", mode="hybrid")
    assert plan.classification.query_class.value == "identifier"
    assert plan.allow_iterative is True
    assert plan.run_dense is True
    assert plan.run_graph is True
    assert plan.run_map is True
    assert "exact" in plan.channels
    assert "dense" in plan.channels
