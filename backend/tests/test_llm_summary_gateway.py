from __future__ import annotations

import pytest
from app.infrastructure.llm_gateway import LLMGateway, _parse_summary_payload
from app.repositories.project_repository import _normalize_github_remote


def test_normalize_github_remote_lowercases():
    assert _normalize_github_remote("git@github.com:Kontxt-dev/Prism.git") == "kontxt-dev/prism"
    assert (
        _normalize_github_remote("https://github.com/Kontxt-dev/Prism") == "kontxt-dev/prism"
    )


def test_parse_summary_payload_array_shape():
    raw = """
    {
      "summaries": [
        {"symbol_id": "a1", "summary": "Handles auth login flow"},
        {"symbol_id": "b2", "summary": "Builds hybrid retrieval plan"}
      ]
    }
    """
    parsed = _parse_summary_payload(raw, {"a1", "b2", "c3"})
    assert parsed == {
        "a1": "Handles auth login flow",
        "b2": "Builds hybrid retrieval plan",
    }


def test_parse_summary_payload_map_shape_and_fence():
    raw = """```json
    {"a1": "One line summary here", "extra": "ignored"}
    ```"""
    parsed = _parse_summary_payload(raw, {"a1"})
    assert parsed == {"a1": "One line summary here"}


def test_parse_summary_payload_regex_fallback():
    raw = 'prefix {"symbol_id": "a1", "summary": "Recovered summary text"} trailing'
    parsed = _parse_summary_payload(raw, {"a1"})
    assert parsed.get("a1") == "Recovered summary text"


@pytest.mark.asyncio
async def test_summarize_batch_repairs_missing_ids(monkeypatch):
    gateway = LLMGateway()
    calls: list[str] = []

    async def fake_complete(*, model, prompt, max_tokens=120, response_format=None):
        calls.append(prompt)
        if "Previous response was invalid" in prompt:
            return '{"summaries":[{"symbol_id":"b","summary":"Second symbol summary here"}]}'
        # First response omits id b
        return '{"summaries":[{"symbol_id":"a","summary":"First symbol summary here"}]}'

    monkeypatch.setattr(gateway, "_complete_with_retry", fake_complete)
    monkeypatch.setattr(gateway, "_primary_model", lambda: "groq/test")
    monkeypatch.setattr("app.infrastructure.llm_gateway._get_client", lambda: object())

    result = await gateway.summarize_symbols_batch(
        [
            {
                "symbol_id": "a",
                "qualified_name": "mod.a",
                "signature": "def a(" + ("x" * 80) + ")",
                "docstring": None,
            },
            {
                "symbol_id": "b",
                "qualified_name": "mod.b",
                "signature": "def b(" + ("y" * 80) + ")",
                "docstring": None,
            },
        ]
    )
    assert result["a"].startswith("First")
    assert result["b"].startswith("Second")
    assert len(calls) == 2
