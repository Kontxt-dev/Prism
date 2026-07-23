from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import dataclass
from typing import Any

from app.config import settings
from app.core.logging import get_logger

logger = get_logger(__name__)

_SUMMARY_MAX_WORDS = 25


@dataclass
class LlmRateState:
    tokens: float
    last_refill: float


def _clip_summary(text: str) -> str:
    cleaned = " ".join(text.strip().split())
    if not cleaned:
        return ""
    words = cleaned.split(" ")
    if len(words) > _SUMMARY_MAX_WORDS:
        cleaned = " ".join(words[:_SUMMARY_MAX_WORDS])
    return cleaned


def _strip_json_fence(raw: str) -> str:
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
    return text.strip()


def _parse_summary_payload(raw: str, expected_ids: set[str]) -> dict[str, str]:
    """Parse map or {summaries:[{symbol_id,summary}]} payloads; keep only expected IDs."""
    text = _strip_json_fence(raw)
    data: Any = None
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        # Balanced-object fallback before regex.
        start = text.find("{")
        end = text.rfind("}")
        if start >= 0 and end > start:
            try:
                data = json.loads(text[start : end + 1])
            except json.JSONDecodeError:
                data = None
        if data is None:
            parsed: dict[str, str] = {}
            for match in re.finditer(
                r'"symbol_id"\s*:\s*"([^"]+)"\s*,\s*"summary"\s*:\s*"((?:\\.|[^"\\])*)"',
                text,
            ):
                sid = match.group(1)
                if sid in expected_ids:
                    parsed[sid] = _clip_summary(match.group(2).replace('\\"', '"'))
            for match in re.finditer(r'"([^"]+)"\s*:\s*"((?:\\.|[^"\\])*)"', text):
                key = match.group(1)
                if key in expected_ids and key not in parsed:
                    parsed[key] = _clip_summary(match.group(2).replace('\\"', '"'))
            return {k: v for k, v in parsed.items() if v}

    parsed_out: dict[str, str] = {}
    if isinstance(data, dict):
        if isinstance(data.get("summaries"), list):
            for entry in data["summaries"]:
                if not isinstance(entry, dict):
                    continue
                sid = str(entry.get("symbol_id") or "").strip()
                summary = _clip_summary(str(entry.get("summary") or ""))
                if sid in expected_ids and summary:
                    parsed_out[sid] = summary
        elif "symbol_id" in data and "summary" in data:
            sid = str(data.get("symbol_id") or "").strip()
            summary = _clip_summary(str(data.get("summary") or ""))
            if sid in expected_ids and summary:
                parsed_out[sid] = summary
        else:
            for key, value in data.items():
                if key in {"summaries", "results"}:
                    continue
                sid = str(key).strip()
                if sid not in expected_ids:
                    continue
                summary = _clip_summary(str(value or ""))
                if summary:
                    parsed_out[sid] = summary
    elif isinstance(data, list):
        for entry in data:
            if not isinstance(entry, dict):
                continue
            sid = str(entry.get("symbol_id") or "").strip()
            summary = _clip_summary(str(entry.get("summary") or ""))
            if sid in expected_ids and summary:
                parsed_out[sid] = summary
    return parsed_out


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
        # Optional secondary provider; unused when Gemini is not configured.
        if settings.gemini_api_key:
            return settings.gemini_model, settings.gemini_api_key
        return None, None

    def is_configured(self) -> bool:
        model, api_key = self._primary_config()
        if model and api_key:
            return True
        fallback_model, fallback_key = self._fallback_config()
        return bool(fallback_model and fallback_key)

    def _resolve_model(self) -> tuple[str | None, str | None]:
        model, api_key = self._primary_config()
        if model and api_key:
            return model, api_key
        return self._fallback_config()

    async def _call_llm(
        self,
        *,
        model: str,
        api_key: str,
        prompt: str,
        max_tokens: int = 120,
        response_format: dict[str, Any] | None = None,
    ) -> str | None:
        try:
            from litellm import acompletion

            kwargs: dict[str, Any] = {
                "model": model,
                "api_key": api_key,
                "messages": [{"role": "user", "content": prompt}],
                "max_tokens": max_tokens,
                "temperature": 0.1,
                "timeout": settings.llm_timeout_sec,
            }
            if response_format is not None:
                kwargs["response_format"] = response_format

            response = await asyncio.wait_for(
                acompletion(**kwargs),
                timeout=settings.llm_timeout_sec,
            )
            content = response.choices[0].message.content
            return content.strip() if content else None
        except Exception as exc:
            logger.warning("llm.request_failed", model=model, error=str(exc))
            # Retry without response_format if the provider rejects it.
            if response_format is not None and "response_format" in str(exc).lower():
                return await self._call_llm(
                    model=model,
                    api_key=api_key,
                    prompt=prompt,
                    max_tokens=max_tokens,
                    response_format=None,
                )
            return None

    async def _complete_with_retry(
        self,
        *,
        model: str,
        api_key: str,
        prompt: str,
        max_tokens: int = 120,
        response_format: dict[str, Any] | None = None,
    ) -> str | None:
        async with self._semaphore:
            if not await self._acquire():
                logger.warning("llm.rate_limited", model=model)
                return None
            for attempt in range(settings.llm_retry_max):
                result = await self._call_llm(
                    model=model,
                    api_key=api_key,
                    prompt=prompt,
                    max_tokens=max_tokens,
                    response_format=response_format,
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
        model, api_key = self._resolve_model()
        if not model or not api_key:
            return None

        prompt = (
            "Write one concise technical line (max 25 words) describing this code symbol. "
            "No markdown.\n"
            f"Symbol: {qualified_name}\n"
            f"Signature: {signature}\n"
            f"Docstring: {docstring or 'none'}"
        )

        raw = await self._complete_with_retry(model=model, api_key=api_key, prompt=prompt)
        return _clip_summary(raw) if raw else None

    def _batch_max_tokens(self, item_count: int) -> int:
        # ~80 completion tokens per summary keeps free-tier Groq from truncating.
        return min(4096, max(256, 80 * max(1, item_count)))

    def _batch_prompt(
        self,
        items: list[dict[str, str]],
        *,
        missing_ids: list[str] | None = None,
        previous_error: str | None = None,
    ) -> str:
        lines = []
        for idx, item in enumerate(items, start=1):
            lines.append(
                f'{idx}. symbol_id={item["symbol_id"]} name={item["qualified_name"]}\n'
                f'   signature: {item["signature"]}\n'
                f'   docstring: {item.get("docstring") or "none"}'
            )
        required = missing_ids or [item["symbol_id"] for item in items]
        prompt = (
            "For each listed code symbol, write one concise technical summary (max 25 words). "
            "Return ONLY valid JSON (no markdown) in this exact shape:\n"
            '{"summaries":[{"symbol_id":"<id>","summary":"<text>"}]}\n'
            "Include every required symbol_id exactly once. JSON must be complete.\n"
            f"Required symbol_ids: {json.dumps(required)}\n"
        )
        if previous_error:
            prompt += f"Previous response was invalid: {previous_error}. Fix and resend full JSON.\n"
        prompt += "\n" + "\n\n".join(lines)
        return prompt

    async def summarize_symbols_batch(
        self,
        items: list[dict[str, str]],
    ) -> dict[str, str]:
        if not items:
            return {}
        model, api_key = self._resolve_model()
        if not model or not api_key:
            return {}

        expected_ids = {str(item["symbol_id"]) for item in items}
        response_format = {"type": "json_object"}
        max_tokens = self._batch_max_tokens(len(items))
        collected: dict[str, str] = {}

        prompt = self._batch_prompt(items)
        raw = await self._complete_with_retry(
            model=model,
            api_key=api_key,
            prompt=prompt,
            max_tokens=max_tokens,
            response_format=response_format,
        )
        if raw:
            collected.update(_parse_summary_payload(raw, expected_ids))

        missing = sorted(expected_ids - set(collected))
        if missing:
            logger.warning(
                "llm.summary_batch_incomplete",
                requested=len(expected_ids),
                returned=len(collected),
                missing=len(missing),
            )
            repair_items = [item for item in items if item["symbol_id"] in set(missing)]
            repair_prompt = self._batch_prompt(
                repair_items,
                missing_ids=missing,
                previous_error=f"omitted {len(missing)} symbol_id(s)",
            )
            repaired_raw = await self._complete_with_retry(
                model=model,
                api_key=api_key,
                prompt=repair_prompt,
                max_tokens=self._batch_max_tokens(len(repair_items)),
                response_format=response_format,
            )
            if repaired_raw:
                collected.update(_parse_summary_payload(repaired_raw, set(missing)))

        logger.info(
            "llm.summary_batch_done",
            requested=len(expected_ids),
            returned=len(collected),
            missing=len(expected_ids - set(collected)),
        )
        return collected

    async def complete(self, prompt: str) -> str | None:
        model, api_key = self._resolve_model()
        if not model or not api_key:
            return None

        return await self._complete_with_retry(model=model, api_key=api_key, prompt=prompt)


_gateway: LLMGateway | None = None


def get_llm_gateway() -> LLMGateway:
    global _gateway
    if _gateway is None:
        _gateway = LLMGateway()
    return _gateway
