"""Tests for chat tool XML coercion, sanitize, and constraint merge."""

from __future__ import annotations

from app.intelligence.query_parser import parse_query_constraints
from app.services.chat_service import (
    _coerce_tool_decision,
    _merge_user_constraints_into_query,
    _parse_text_tool_calls,
    _sanitize_assistant_output,
)


def test_parse_hermes_tool_call():
    text = (
        "<tool_call>\n"
        "<function=search_codebase>\n"
        "<parameter=query> stripe webhook\n"
        "<parameter=limit> 10\n"
        "</tool_call>"
    )
    calls = _parse_text_tool_calls(text)
    assert len(calls) == 1
    assert calls[0]["name"] == "search_codebase"
    import json

    args = json.loads(calls[0]["arguments"])
    assert "stripe webhook" in args["query"]
    assert args["limit"] == 10


def test_coerce_promotes_text_tools_and_clears_markup():
    decision = {
        "content": "<tool_call><function=search_codebase><parameter=query> webhook</tool_call>",
        "tool_calls": [],
    }
    out = _coerce_tool_decision(decision)
    assert out is not None
    assert len(out["tool_calls"]) == 1
    assert out["tool_calls"][0]["name"] == "search_codebase"
    assert not (out.get("content") or "").strip()


def test_sanitize_rejects_tool_dump_and_no_response():
    assert _sanitize_assistant_output("(no response)") == ""
    assert (
        _sanitize_assistant_output(
            "<tool_call><function=search_codebase><parameter=query> x</tool_call>"
        )
        == ""
    )
    assert "webhook" in _sanitize_assistant_output("The webhook lives in billing.py")


def test_merge_user_exclusions_into_search_query():
    user = "Where is Stripe webhook? Do not use demos or stripe_block_demo. Prefer real API routes."
    merged = _merge_user_constraints_into_query(user, "stripe webhook")
    lower = merged.lower()
    assert "do not use demos" in lower
    assert "stripe_block_demo" in lower
    assert "prefer" in lower


def test_parse_multi_or_exclusions():
    c = parse_query_constraints("Do not use demos or stripe_block_demo. Prefer real API routes.")
    excl = {e.lower() for e in c.exclusions}
    assert "demos" in excl
    assert "stripe_block_demo" in excl
    prefs = {p.lower() for p in c.preferences}
    assert "api" in prefs or "routes" in prefs
