from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import dataclass

from app.config import settings
from app.core.logging import get_logger

logger = get_logger(__name__)


@dataclass
class LlmRateState:
    tokens: float
    last_refill: float


class LLMGateway:
    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._semaphore = asyncio.Semaphore(settings.llm_max_concurrent)
        self._rpm_tokens = float(settings.llm_max_rpm)
        self._state = LlmRateState(tokens=self._rpm_tokens, last_refill=time.monotonic())

    def _refill(self) -> None:
        now = time.monotonic()
        elapsed = now - self._state.last_refill
        if elapsed >= 60:
            self._state.tokens = self._rpm_tokens
            self._state.last_refill = now

    async def _acquire(self) -> bool:
        async with self._lock:
            self._refill()
            if self._state.tokens < 1:
                return False
            self._state.tokens -= 1
            return True

    def _primary_config(self) -> tuple[str | None, str | None]:
        model = (settings.llm_model or "").strip() or None
        api_key = (settings.llm_api_key or "").strip() or None
        if model and api_key:
            return model, api_key
        return None, None

    def _fallback_config(self) -> tuple[str | None, str | None]:
        if settings.gemini_api_key:
            return settings.gemini_model, settings.gemini_api_key
        return None, None

    def is_configured(self) -> bool:
        model, api_key = self._primary_config()
        if model and api_key:
            return True
        fallback_model, fallback_key = self._fallback_config()
        return bool(fallback_model and fallback_key)

    async def _call_llm(self, *, model: str, api_key: str, prompt: str, max_tokens: int = 120) -> str | None:
        try:
            from litellm import acompletion

            response = await asyncio.wait_for(
                acompletion(
                    model=model,
                    api_key=api_key,
                    messages=[{"role": "user", "content": prompt}],
                    max_tokens=max_tokens,
                    temperature=0.1,
                    timeout=settings.llm_timeout_sec,
                ),
                timeout=settings.llm_timeout_sec,
            )
            content = response.choices[0].message.content
            return content.strip() if content else None
        except Exception as exc:
            logger.warning("llm.request_failed", model=model, error=str(exc))
            return None

    async def _complete_with_retry(self, *, model: str, api_key: str, prompt: str, max_tokens: int = 120) -> str | None:
        async with self._semaphore:
            if not await self._acquire():
                logger.warning("llm.rate_limited", model=model)
                return None
            for attempt in range(settings.llm_retry_max):
                result = await self._call_llm(
                    model=model, api_key=api_key, prompt=prompt, max_tokens=max_tokens
                )
                if result is not None:
                    return result
                if attempt + 1 < settings.llm_retry_max:
                    await asyncio.sleep(1.5 * (attempt + 1))
        return None

    async def summarize_symbol(
        self,
        *,
        qualified_name: str,
        signature: str,
        docstring: str | None,
    ) -> str | None:
        model, api_key = self._primary_config()
        if not model or not api_key:
            model, api_key = self._fallback_config()
        if not model or not api_key:
            return None

        prompt = (
            "Write one concise technical line (max 25 words) describing this code symbol. "
            "No markdown.\n"
            f"Symbol: {qualified_name}\n"
            f"Signature: {signature}\n"
            f"Docstring: {docstring or 'none'}"
        )

        return await self._complete_with_retry(model=model, api_key=api_key, prompt=prompt)

    async def summarize_symbols_batch(
        self,
        items: list[dict[str, str]],
    ) -> dict[str, str]:
        if not items:
            return {}
        model, api_key = self._primary_config()
        if not model or not api_key:
            model, api_key = self._fallback_config()
        if not model or not api_key:
            return {}

        lines = []
        for idx, item in enumerate(items, start=1):
            lines.append(
                f'{idx}. id={item["symbol_id"]} name={item["qualified_name"]}\n'
                f'   signature: {item["signature"]}\n'
                f'   docstring: {item.get("docstring") or "none"}'
            )
        prompt = (
            "For each numbered symbol, write one concise technical summary (max 25 words). "
            "Return ONLY valid JSON object mapping symbol_id to summary string. No markdown.\n\n"
            + "\n\n".join(lines)
        )
        raw = await self._complete_with_retry(model=model, api_key=api_key, prompt=prompt, max_tokens=800)
        if not raw:
            return {}

        parsed: dict[str, str] = {}
        try:
            data = json.loads(raw)
            if isinstance(data, dict):
                parsed = {str(k): str(v).strip() for k, v in data.items() if v}
        except json.JSONDecodeError:
            for match in re.finditer(r'"([^"]+)"\s*:\s*"([^"]+)"', raw):
                parsed[match.group(1)] = match.group(2).strip()
        return parsed

    async def complete(self, prompt: str) -> str | None:
        model, api_key = self._primary_config()
        if not model or not api_key:
            model, api_key = self._fallback_config()
        if not model or not api_key:
            return None

        return await self._complete_with_retry(model=model, api_key=api_key, prompt=prompt)


_gateway: LLMGateway | None = None


def get_llm_gateway() -> LLMGateway:
    global _gateway
    if _gateway is None:
        _gateway = LLMGateway()
    return _gateway
