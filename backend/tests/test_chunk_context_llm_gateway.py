"""Enrich-pool LLM gateway: adaptive rate limiting and 429 retry behavior."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from app.config import settings
from app.infrastructure.llm_gateway import LLMGateway, LlmResult


@pytest.fixture
def gateway():
    gw = LLMGateway(pool="default")
    yield gw


@pytest.fixture
def enrich_gateway():
    gw = LLMGateway(pool="enrich")
    with patch.object(LLMGateway, "_enrich_model", return_value="gemini-2.5-flash"):
        yield gw


async def test_enrich_pool_waits_for_rpm_token(monkeypatch, enrich_gateway):
    monkeypatch.setattr(settings, "enrich_llm_rpm_wait_max_sec", 1.0)
    calls = {"n": 0}

    async def acquire_side_effect():
        calls["n"] += 1
        return calls["n"] >= 2

    with patch.object(enrich_gateway, "_acquire", side_effect=acquire_side_effect):
        ok = await enrich_gateway._acquire_with_wait()
    assert ok is True
    assert calls["n"] >= 2


async def test_enrich_pool_429_retries_then_succeeds(monkeypatch, enrich_gateway):
    monkeypatch.setattr(settings, "enrich_llm_429_max_retries", 3)
    monkeypatch.setattr(settings, "enrich_llm_429_backoff_base_sec", 0.01)
    monkeypatch.setattr(settings, "enrich_llm_429_backoff_max_sec", 0.05)
    attempts = {"n": 0}

    async def flaky_call(**kwargs):
        attempts["n"] += 1
        if attempts["n"] == 1:
            from app.infrastructure.llm_gateway import LlmRateLimitError

            raise LlmRateLimitError("429")
        return LlmResult(text="ok", finish_reason="stop")

    with (
        patch.object(enrich_gateway, "_acquire_with_wait", return_value=True),
        patch.object(enrich_gateway, "_call_llm", side_effect=flaky_call),
    ):
        result = await enrich_gateway._complete_detailed_adaptive(
            model="gemini-2.5-flash",
            prompt="test",
            max_tokens=64,
        )
    assert result is not None
    assert result.text == "ok"
    assert attempts["n"] == 2


async def test_chat_pool_does_not_use_adaptive_path(gateway):
    assert gateway._adaptive_rate_limit is False


async def test_enrich_exhausted_retries_return_none_without_poisoning_chat_gateway(
    monkeypatch,
):
    from app.infrastructure import llm_gateway as lg
    from app.infrastructure.llm_gateway import LlmRateLimitError

    lg._gateway = None
    lg._enrich_gateway = None
    chat = lg.get_llm_gateway()
    enrich = lg.get_enrich_llm_gateway()

    monkeypatch.setattr(settings, "enrich_llm_429_max_retries", 2)
    monkeypatch.setattr(settings, "enrich_llm_429_backoff_base_sec", 0.01)
    monkeypatch.setattr(settings, "enrich_llm_429_backoff_max_sec", 0.05)

    async def always_rate_limited(**kwargs):
        raise LlmRateLimitError("429")

    with (
        patch.object(enrich, "_acquire_with_wait", return_value=True),
        patch.object(enrich, "_call_llm", side_effect=always_rate_limited),
    ):
        result = await enrich._complete_detailed_adaptive(
            model="gemini-2.5-flash",
            prompt="test",
            max_tokens=64,
        )

    assert result is None
    assert not enrich.provider_quota_exhausted()
    assert not chat.provider_quota_exhausted()
    assert await chat._acquire() is True
