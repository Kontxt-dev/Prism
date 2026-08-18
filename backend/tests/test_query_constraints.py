"""Tests for query constraint parsing and application."""

from __future__ import annotations

from app.intelligence.query_parser import apply_constraints, parse_query_constraints


def test_parse_do_not_use_exclusion():
    c = parse_query_constraints(
        "Implement KAN-115. Do not use stripe_block_demo. Prefer billing routes."
    )
    assert any("stripe_block_demo" in e.lower() for e in c.exclusions)
    assert any("billing" in p.lower() for p in c.preferences)


def test_parse_avoid_and_prefer_over():
    c = parse_query_constraints("Prefer billing over demos. Avoid fixtures.")
    assert any("fixtures" in e.lower() for e in c.exclusions)
    assert any("billing" in p.lower() for p in c.preferences)
    assert any(over.lower() == "demos" for _, over in c.preference_over)


def test_apply_constraints_penalizes_excluded_paths():
    rows = [
        {"symbol_id": "a", "file_path": "backend/demos/stripe_block_demo/agent.py", "score": 10.0},
        {"symbol_id": "b", "file_path": "backend/token_service/app/api/routes/billing.py", "score": 8.0},
    ]
    c = parse_query_constraints("Do not use stripe_block_demo. Prefer billing.")
    out = apply_constraints(rows, c)
    assert out[0]["symbol_id"] == "b"
    assert out[1]["score"] < 10.0
    assert "exclusion_penalty" in (out[1].get("match_channels") or [])
