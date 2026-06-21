import pytest

from app.core.rate_limit import evaluate_sliding_window_counter
from app.infrastructure.rate_limiter import MemoryRateLimitBackend


def test_sliding_window_counter_allows_under_limit():
    result = evaluate_sliding_window_counter(
        current_count=0,
        previous_count=0,
        limit=5,
        window_seconds=60,
        now=1000.0,
    )

    assert result.allowed is True
    assert result.remaining == 4


def test_sliding_window_counter_blocks_at_limit():
    result = evaluate_sliding_window_counter(
        current_count=5,
        previous_count=0,
        limit=5,
        window_seconds=60,
        now=1000.0,
    )

    assert result.allowed is False
    assert result.remaining == 0


def test_sliding_window_counter_weights_previous_window():
    result = evaluate_sliding_window_counter(
        current_count=2,
        previous_count=10,
        limit=5,
        window_seconds=60,
        now=1060.0,
    )

    assert result.allowed is False


@pytest.mark.asyncio
async def test_memory_backend_enforces_limit():
    backend = MemoryRateLimitBackend()

    first = await backend.check("user:abc", limit=2, window_seconds=60)
    second = await backend.check("user:abc", limit=2, window_seconds=60)
    third = await backend.check("user:abc", limit=2, window_seconds=60)

    assert first.allowed is True
    assert second.allowed is True
    assert third.allowed is False


@pytest.mark.asyncio
async def test_memory_backend_isolates_keys():
    backend = MemoryRateLimitBackend()

    await backend.check("user:a", limit=1, window_seconds=60)
    blocked = await backend.check("user:a", limit=1, window_seconds=60)
    allowed = await backend.check("user:b", limit=1, window_seconds=60)

    assert blocked.allowed is False
    assert allowed.allowed is True
