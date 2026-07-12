from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass

from app.config import settings
from app.core.logging import get_logger

logger = get_logger(__name__)


@dataclass
class GeminiRateState:
    tokens: float
    last_refill: float


class GeminiGateway:
    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._rpm_tokens = float(settings.gemini_max_rpm)
        self._state = GeminiRateState(tokens=self._rpm_tokens, last_refill=time.monotonic())
        self._daily_count = 0

    def _refill(self) -> None:
        now = time.monotonic()
        elapsed = now - self._state.last_refill
        if elapsed >= 60:
            self._state.tokens = self._rpm_tokens
            self._state.last_refill = now

    async def _acquire(self) -> bool:
        async with self._lock:
            self._refill()
            if self._daily_count >= settings.gemini_summary_daily_cap:
                return False
            if self._state.tokens < 1:
                return False
            self._state.tokens -= 1
            self._daily_count += 1
            return True

    async def summarize_symbol(
        self,
        *,
        qualified_name: str,
        signature: str,
        docstring: str | None,
    ) -> str | None:
        if not settings.gemini_api_key:
            return None
        if not await self._acquire():
            logger.warning("gemini.rate_limited")
            return None

        prompt = (
            "Write one concise technical line (max 25 words) describing this code symbol. "
            "No markdown.\n"
            f"Symbol: {qualified_name}\n"
            f"Signature: {signature}\n"
            f"Docstring: {docstring or 'none'}"
        )

        try:
            from litellm import acompletion

            response = await acompletion(
                model=settings.gemini_model,
                api_key=settings.gemini_api_key,
                messages=[{"role": "user", "content": prompt}],
                max_tokens=60,
                temperature=0.1,
            )
            content = response.choices[0].message.content
            return content.strip() if content else None
        except Exception as exc:
            logger.warning("gemini.summary_failed", error=str(exc))
            return None


_gateway: GeminiGateway | None = None


def get_gemini_gateway() -> GeminiGateway:
    global _gateway
    if _gateway is None:
        _gateway = GeminiGateway()
    return _gateway
