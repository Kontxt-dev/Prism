"""Chunk-context generation: budget, truncation salvage, retry and split."""

from __future__ import annotations

import json
from unittest.mock import patch

import pytest
from app.infrastructure.llm_gateway import (
    LLMGateway,
    LlmResult,
    _context_batch_max_tokens,
    _parse_context_payload,
)


def _chunks(n: int) -> list[dict]:
    return [
        {
            "chunk_id": f"{i:064x}",
            "start_line": i * 10,
            "end_line": i * 10 + 9,
            "text": f"def fn_{i}(): return {i}",
        }
        for i in range(1, n + 1)
    ]


def _payload(indices) -> str:
    return json.dumps({"contexts": [{"i": i, "context": f"context for {i}"} for i in indices]})


def test_budget_clears_measured_demand():
    assert _context_batch_max_tokens(12) == 2400


def test_budget_has_a_floor_and_a_ceiling():
    assert _context_batch_max_tokens(1) == 512
    assert _context_batch_max_tokens(10_000) == 8192


def test_parses_a_whole_reply():
    assert _parse_context_payload(_payload([1, 2, 3]), 3) == (
        {1: "context for 1", 2: "context for 2", 3: "context for 3"},
        None,
    )


def test_salvages_rows_from_a_truncated_reply():
    mapping, err = _parse_context_payload(_payload([1, 2, 3])[:-28], 3)
    assert mapping[1] == "context for 1"
    assert mapping[2] == "context for 2"
    assert err and err.startswith("truncated_json")


def test_salvage_keeps_escaped_quotes_intact():
    raw = '{"contexts": [{"i": 1, "context": "parses \\"argv\\" flags"}, {"i": 2, "cont'
    mapping, err = _parse_context_payload(raw, 2)
    assert mapping == {1: 'parses "argv" flags'}
    assert err and err.startswith("truncated_json")


def test_drops_indices_outside_the_batch():
    assert _parse_context_payload(_payload([1, 99]), 2) == ({1: "context for 1"}, None)


def test_flags_an_empty_reply():
    assert _parse_context_payload("", 4) == ({}, "empty")


@pytest.fixture
def gateway():
    gw = LLMGateway()
    with (
        patch.object(LLMGateway, "_contextual_enrichment_model", return_value="gemini-2.5-flash"),
        patch("app.infrastructure.llm_gateway._get_client", return_value=object()),
    ):
        yield gw


async def test_maps_indices_back_to_chunk_ids(gateway):
    chunks = _chunks(3)
    with patch.object(
        LLMGateway,
        "_complete_detailed",
        return_value=LlmResult(text=_payload([1, 2, 3]), finish_reason="stop"),
    ):
        out = await gateway.generate_chunk_contexts_batch(
            file_path="a.py", file_content="src", chunks=chunks
        )
    assert set(out) == {c["chunk_id"] for c in chunks}
    assert out[chunks[0]["chunk_id"]] == "context for 1"


async def test_chunk_ids_never_reach_the_prompt(gateway):
    chunks = _chunks(2)
    seen = {}

    async def capture(**kwargs):
        seen.update(kwargs)
        return LlmResult(text=_payload([1, 2]), finish_reason="stop")

    with patch.object(LLMGateway, "_complete_detailed", side_effect=capture):
        await gateway.generate_chunk_contexts_batch(
            file_path="a.py", file_content="src", chunks=chunks
        )
    for chunk in chunks:
        assert chunk["chunk_id"] not in seen["prompt"]
    assert seen["response_format"]["type"] == "json_schema"


async def test_truncation_retries_at_a_larger_budget(gateway):
    chunks = _chunks(4)
    calls: list[int] = []

    async def flaky(**kwargs):
        calls.append(kwargs["max_tokens"])
        if len(calls) == 1:
            return LlmResult(text=_payload([1, 2])[:-20], finish_reason="length")
        return LlmResult(text=_payload([1, 2, 3, 4]), finish_reason="stop")

    with patch.object(LLMGateway, "_complete_detailed", side_effect=flaky):
        out = await gateway.generate_chunk_contexts_batch(
            file_path="a.py", file_content="src", chunks=chunks
        )
    assert len(out) == 4
    assert calls[1] == calls[0] * 2


async def test_splits_the_batch_when_a_retry_still_falls_short(gateway):
    chunks = _chunks(4)

    async def partial(**kwargs):
        return LlmResult(text=_payload([1]), finish_reason="stop")

    with patch.object(LLMGateway, "_complete_detailed", side_effect=partial):
        out = await gateway.generate_chunk_contexts_batch(
            file_path="a.py", file_content="src", chunks=chunks
        )
    assert len(out) > 1
    assert set(out) <= {c["chunk_id"] for c in chunks}


async def test_split_recursion_is_bounded(gateway):
    calls = []

    async def never_answers(**kwargs):
        calls.append(1)
        return LlmResult(text='{"contexts": []}', finish_reason="stop")

    with patch.object(LLMGateway, "_complete_detailed", side_effect=never_answers):
        out = await gateway.generate_chunk_contexts_batch(
            file_path="a.py", file_content="src", chunks=_chunks(8)
        )
    assert out == {}
    assert len(calls) < 40
