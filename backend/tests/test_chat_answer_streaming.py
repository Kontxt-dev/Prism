"""Chat final-answer path must forward live text-delta tokens, not one blob."""

from __future__ import annotations

import pytest

from app.services.chat_service import generate_final_answer


class _ChunkGateway:
    def __init__(self, chunks: list[str]):
        self.chunks = chunks
        self.stream_payloads: list[list[dict]] = []

    async def stream_chat(self, messages, *, max_tokens=None, meta=None, temperature=0.2):
        self.stream_payloads.append(list(messages))
        text = "".join(self.chunks)
        if meta is not None:
            meta["finish_reason"] = "stop"
            meta["chars"] = len(text)
        for chunk in self.chunks:
            yield chunk


@pytest.mark.asyncio
async def test_generate_final_answer_forwards_on_delta() -> None:
    gateway = _ChunkGateway(["Hel", "lo ", "world"])
    seen: list[str] = []

    async def on_delta(delta: str) -> None:
        seen.append(delta)

    answer, meta = await generate_final_answer(
        gateway,
        [{"role": "user", "content": "hi"}],
        on_delta=on_delta,
    )
    assert answer == "Hello world"
    assert seen == ["Hel", "lo ", "world"]
    assert meta.get("finish_reason") == "stop"
