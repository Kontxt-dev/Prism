from __future__ import annotations

import asyncio
import functools
import json
import random
import re
import time
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from google import genai
from google.genai import errors as genai_errors
from google.genai import types
from google.oauth2 import service_account

from app.config import settings
from app.core.logging import get_correlation_id, get_logger
from app.infrastructure.llm_pricing import PRICING_VERSION, compute_cost_usd
from app.observability import usage_context as uctx
from app.observability.usage_recorder import record_usage

logger = get_logger(__name__)

_SUMMARY_MAX_WORDS = 25

_CONTEXT_MAX_OUTPUT_TOKENS = 8192
_CONTEXT_MIN_OUTPUT_TOKENS = 512
_CONTEXT_MAX_SPLIT_DEPTH = 3

_CHUNK_CONTEXT_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "contexts": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "i": {"type": "INTEGER"},
                    "context": {"type": "STRING"},
                },
                "required": ["i", "context"],
            },
        }
    },
    "required": ["contexts"],
}

_CONTEXT_ROW_RE = re.compile(
    r'\{\s*"i"\s*:\s*(\d+)\s*,\s*"context"\s*:\s*"((?:[^"\\]|\\.)*)"\s*\}'
)


def _context_batch_max_tokens(chunk_count: int) -> int:
    per_chunk = int(getattr(settings, "contextual_enrichment_tokens_per_chunk", 200) or 200)
    return min(
        _CONTEXT_MAX_OUTPUT_TOKENS,
        max(_CONTEXT_MIN_OUTPUT_TOKENS, per_chunk * max(1, chunk_count)),
    )


def _parse_context_payload(raw: str, chunk_count: int) -> tuple[dict[int, str], str | None]:
    if not raw:
        return {}, "empty"

    cleaned = _strip_json_fence(raw)
    out: dict[int, str] = {}

    def _keep(idx: Any, ctx: Any) -> None:
        try:
            i = int(idx)
        except (TypeError, ValueError):
            return
        text = str(ctx or "").strip()
        if text and 1 <= i <= chunk_count:
            out[i] = text[:400]

    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        for match in _CONTEXT_ROW_RE.finditer(cleaned):
            try:
                _keep(match.group(1), json.loads(f'"{match.group(2)}"'))
            except json.JSONDecodeError:
                continue
        return out, f"truncated_json: {str(exc)[:80]}"

    rows = data.get("contexts") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return out, "missing_contexts_array"
    for row in rows:
        if isinstance(row, dict):
            _keep(row.get("i"), row.get("context"))
    return out, None


def _generation_config(
    max_tokens: int, temperature: float, response_format: dict[str, Any] | None
) -> types.GenerateContentConfig:
    config = types.GenerateContentConfig(
        max_output_tokens=max_tokens,
        temperature=temperature,
        thinking_config=types.ThinkingConfig(thinking_budget=0),
        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
    )
    if response_format:
        kind = response_format.get("type")
        if kind == "json_object":
            config.response_mime_type = "application/json"
        elif kind == "json_schema" and response_format.get("schema"):
            config.response_mime_type = "application/json"
            config.response_schema = response_format["schema"]
    return config


@dataclass(frozen=True)
class LlmResult:
    text: str
    finish_reason: str | None = None
    output_tokens: int = 0

    @property
    def truncated(self) -> bool:
        return (self.finish_reason or "").lower() in {"length", "max_tokens"}


_FINISH_REASON_MAP = {
    "STOP": "stop",
    "MAX_TOKENS": "length",
    "SAFETY": "content_filter",
    "RECITATION": "content_filter",
    "OTHER": "stop",
}


def _map_finish_reason(reason: Any) -> str | None:
    if not reason:
        return None
    name = reason.name if hasattr(reason, "name") else str(reason)
    return _FINISH_REASON_MAP.get(name, name.lower())


def _messages_to_contents(
    messages: list[dict[str, Any]],
) -> tuple[list[types.Content], str | None]:
    contents: list[types.Content] = []
    system_parts: list[str] = []
    call_names: dict[str, str] = {}
    for m in messages:
        role = m.get("role")
        if role == "system":
            text = m.get("content") or ""
            if text:
                system_parts.append(text)
            continue
        if role == "assistant":
            tool_calls = m.get("tool_calls") or []
            parts: list[types.Part] = []
            text = m.get("content")
            if text:
                parts.append(types.Part(text=text))
            for tc in tool_calls:
                fn = tc.get("function") or {}
                name = fn.get("name") or ""
                call_names[str(tc.get("id") or "")] = name
                try:
                    args = json.loads(fn.get("arguments") or "{}")
                except json.JSONDecodeError:
                    args = {}
                parts.append(types.Part(function_call=types.FunctionCall(name=name, args=args)))
            if not parts:
                parts = [types.Part(text="")]
            contents.append(types.Content(role="model", parts=parts))
            continue
        if role == "tool":
            name = call_names.get(str(m.get("tool_call_id") or ""), "")
            content = m.get("content")
            response_payload = (
                content if isinstance(content, dict) else {"content": str(content or "")}
            )
            part = types.Part(
                function_response=types.FunctionResponse(name=name, response=response_payload)
            )
            if contents and contents[-1].role == "function":
                (contents[-1].parts or []).append(part)
            else:
                contents.append(types.Content(role="function", parts=[part]))
            continue
        contents.append(
            types.Content(role="user", parts=[types.Part(text=m.get("content") or "")])
        )
    system_instruction = "\n\n".join(system_parts) if system_parts else None
    return contents, system_instruction


def _tools_to_genai(tools: list[dict[str, Any]]) -> list[types.Tool]:
    declarations = []
    for t in tools:
        fn = t.get("function") or t
        declarations.append(
            types.FunctionDeclaration(
                name=fn.get("name"),
                description=fn.get("description") or "",
                parameters_json_schema=fn.get("parameters")
                or {"type": "object", "properties": {}},
            )
        )
    return [types.Tool(function_declarations=declarations)]


def _tool_choice_to_config(tool_choice: str | dict[str, Any]) -> types.ToolConfig:
    if tool_choice == "none":
        return types.ToolConfig(function_calling_config=types.FunctionCallingConfig(mode="NONE"))
    # "required"/"any": the model must call something, but picks which. Only the
    # single-named form was reachable before, so a caller that knew the evidence
    # was incomplete still had no way to insist the model go look.
    if tool_choice in {"required", "any"}:
        return types.ToolConfig(function_calling_config=types.FunctionCallingConfig(mode="ANY"))
    if isinstance(tool_choice, dict):
        name = (tool_choice.get("function") or {}).get("name")
        if name:
            return types.ToolConfig(
                function_calling_config=types.FunctionCallingConfig(
                    mode="ANY", allowed_function_names=[name]
                )
            )
    return types.ToolConfig(function_calling_config=types.FunctionCallingConfig(mode="AUTO"))


def _response_parts(
    response: types.GenerateContentResponse,
) -> tuple[str | None, str | None, list[types.Part], str | None]:
    candidates = response.candidates or []
    if not candidates:
        return None, None, [], None
    cand0 = candidates[0]
    finish_reason = _map_finish_reason(cand0.finish_reason)
    parts = (cand0.content.parts if cand0.content else None) or []
    text_chunks: list[str] = []
    thought_chunks: list[str] = []
    for p in parts:
        if not p.text:
            continue
        (thought_chunks if p.thought else text_chunks).append(p.text)
    content = "".join(text_chunks) if text_chunks else None
    thought = "".join(thought_chunks) if thought_chunks else None
    return content, finish_reason, parts, thought


def _modality_rows(details: Any) -> list[dict[str, Any]] | None:
    """Flatten a ``*_tokens_details`` list into JSON-safe modality counts."""
    if not details:
        return None
    rows: list[dict[str, Any]] = []
    for entry in details:
        modality = getattr(entry, "modality", None)
        name = getattr(modality, "name", None) or (str(modality) if modality else "UNKNOWN")
        rows.append({"modality": name, "tokens": int(getattr(entry, "token_count", 0) or 0)})
    return rows or None


def _usage_metrics(response: Any) -> dict[str, Any]:
    """Pull every billable counter Vertex reports off a response.

    ``promptTokenCount`` already contains the cached tokens, and
    ``thoughtsTokenCount`` is billed at the output rate — both are handled in
    :func:`app.infrastructure.llm_pricing.compute_cost_usd`, not here.
    """
    out: dict[str, Any] = {
        "prompt_tokens": 0,
        "cached_prompt_tokens": 0,
        "output_tokens": 0,
        "thoughts_tokens": 0,
        "tool_prompt_tokens": 0,
        "total_tokens": 0,
        "traffic_type": None,
        "modality_json": None,
        "usage_source": "missing",
    }
    usage = getattr(response, "usage_metadata", None)
    if usage is None:
        return out

    def _count(name: str) -> int:
        return int(getattr(usage, name, None) or 0)

    out["prompt_tokens"] = _count("prompt_token_count")
    out["cached_prompt_tokens"] = _count("cached_content_token_count")
    out["output_tokens"] = _count("candidates_token_count")
    out["thoughts_tokens"] = _count("thoughts_token_count")
    out["tool_prompt_tokens"] = _count("tool_use_prompt_token_count")
    out["total_tokens"] = _count("total_token_count") or (
        out["prompt_tokens"] + out["output_tokens"] + out["thoughts_tokens"]
    )
    traffic = getattr(usage, "traffic_type", None)
    if traffic is not None:
        out["traffic_type"] = getattr(traffic, "name", None) or str(traffic)
    modality = {
        "prompt": _modality_rows(getattr(usage, "prompt_tokens_details", None)),
        "candidates": _modality_rows(getattr(usage, "candidates_tokens_details", None)),
        "cache": _modality_rows(getattr(usage, "cache_tokens_details", None)),
        "tool_prompt": _modality_rows(getattr(usage, "tool_use_prompt_tokens_details", None)),
    }
    modality = {k: v for k, v in modality.items() if v}
    out["modality_json"] = modality or None
    out["usage_source"] = "reported"
    return out


def _thinking_config(budget: Any, *, include_thoughts: bool) -> types.ThinkingConfig | None:
    """Explicit thinking config for the chat paths.

    Gemini 2.5 bills thought tokens at the output rate, and the streaming and
    tool-calling paths previously left thinking entirely at the provider
    default. A budget of -1 keeps that dynamic behaviour; >= 0 caps it.
    """
    try:
        value = int(budget)
    except (TypeError, ValueError):
        value = -1
    if value < 0 and not include_thoughts:
        return None
    config = types.ThinkingConfig()
    if include_thoughts:
        config.include_thoughts = True
    if value >= 0:
        config.thinking_budget = value
    return config


def _error_code(exc: BaseException) -> str:
    code = getattr(exc, "code", None)
    if code is not None:
        return str(code)[:64]
    return type(exc).__name__[:64]


@contextmanager
def _default_operation(default: str) -> Iterator[None]:
    """Label calls with ``default`` unless a caller already set an operation."""
    ctx = uctx.current_usage_context()
    if ctx is not None and ctx.operation and ctx.operation != uctx.OP_UNKNOWN:
        yield
        return
    with uctx.usage_scope(operation=default):
        yield


def _labelled(operation: str):
    """Tag every LLM call a coroutine makes, unless the caller set a label."""

    def decorate(fn):
        @functools.wraps(fn)
        async def wrapper(*args: Any, **kwargs: Any):
            with _default_operation(operation):
                return await fn(*args, **kwargs)

        return wrapper

    return decorate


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


_client: genai.Client | None = None


def _get_client() -> genai.Client | None:
    global _client
    if _client is not None:
        return _client
    key_file = (settings.llm_service_account_file or "").strip()
    project = (settings.llm_gcp_project or "").strip()
    if not key_file or not project:
        return None
    credentials = service_account.Credentials.from_service_account_file(
        key_file, scopes=["https://www.googleapis.com/auth/cloud-platform"]
    )
    _client = genai.Client(
        vertexai=True,
        credentials=credentials,
        project=project,
        location=settings.llm_gcp_location,
    )
    return _client


class LlmRateLimitError(Exception):
    """Transient Vertex/client rate limit (429 or RPM bucket empty)."""


class LlmQuotaExhaustedError(Exception):
    """LLM provider quota exhausted for this pool."""


class LLMGateway:
    def __init__(self, *, pool: str = "default") -> None:
        self._pool = pool
        self._lock = asyncio.Lock()
        if pool == "enrich":
            max_conc = int(
                getattr(settings, "enrich_llm_max_concurrent", None)
                or settings.llm_max_concurrent
            )
            max_rpm = int(
                getattr(settings, "enrich_llm_max_rpm", None) or settings.llm_max_rpm
            )
            self._adaptive_rate_limit = True
        else:
            max_conc = settings.llm_max_concurrent
            max_rpm = settings.llm_max_rpm
            self._adaptive_rate_limit = False
        self._semaphore = asyncio.Semaphore(max(1, max_conc))
        self._rpm_tokens = float(max(1, max_rpm))
        self._state = LlmRateState(tokens=self._rpm_tokens, last_refill=time.monotonic())
        self._provider_quota_exhausted = False
        self._quota_exhausted_at: float | None = None

    def provider_quota_exhausted(self) -> bool:
        return self._provider_quota_exhausted

    def _maybe_clear_quota_cooldown(self) -> None:
        if not self._provider_quota_exhausted or self._quota_exhausted_at is None:
            return
        cooldown = float(getattr(settings, "enrich_llm_quota_cooldown_sec", 90) or 90)
        if time.monotonic() - self._quota_exhausted_at >= cooldown:
            self._provider_quota_exhausted = False
            self._quota_exhausted_at = None
            logger.info("llm.quota_cooldown_cleared", pool=self._pool)

    def _mark_quota_exhausted(self) -> None:
        self._provider_quota_exhausted = True
        self._quota_exhausted_at = time.monotonic()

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

    async def _acquire_with_wait(self) -> bool:
        if not self._adaptive_rate_limit:
            return await self._acquire()
        deadline = time.monotonic() + float(
            getattr(settings, "enrich_llm_rpm_wait_max_sec", 30.0) or 30.0
        )
        while time.monotonic() < deadline:
            self._maybe_clear_quota_cooldown()
            if await self._acquire():
                return True
            await asyncio.sleep(0.1 + random.random() * 0.4)
        logger.warning("llm.rate_limited", pool=self._pool)
        return False

    def _primary_model(self) -> str | None:
        return (settings.llm_model or "").strip() or None

    def _enrich_model(self) -> str | None:
        return (
            (getattr(settings, "enrich_llm_model", None) or "").strip()
            or (getattr(settings, "contextual_enrichment_model", None) or "").strip()
            or self._retrieval_model()
        )

    def _index_model(self) -> str | None:
        """Model for index-time work (summaries, chunk contexts).

        Callers reach these through ``get_enrich_llm_gateway()``, so the enrich
        model is the right answer; the default pool keeps the primary model for
        any ad-hoc use.
        """
        return self._enrich_model() if self._pool == "enrich" else self._primary_model()

    def is_configured(self) -> bool:
        model = self._enrich_model() if self._pool == "enrich" else self._primary_model()
        return bool(model and _get_client())

    def _retrieval_model(self) -> str | None:
        return (settings.retrieval_llm_model or "").strip() or self._primary_model()

    def _record_usage(
        self,
        *,
        model: str,
        call_kind: str,
        attempt: int,
        started: float,
        response: Any = None,
        status: str = "ok",
        error: BaseException | None = None,
        ttft_ms: int | None = None,
        finish_reason: str | None = None,
        operation: str | None = None,
    ) -> None:
        """Emit one usage row. Best-effort: metering never breaks a call."""
        try:
            metrics = _usage_metrics(response)
            ctx = uctx.current_usage_context() or uctx.UsageContext()
            served_model = getattr(response, "model_version", None) or model
            cost = compute_cost_usd(
                model=served_model,
                prompt_tokens=metrics["prompt_tokens"],
                cached_prompt_tokens=metrics["cached_prompt_tokens"],
                output_tokens=metrics["output_tokens"],
                thoughts_tokens=metrics["thoughts_tokens"],
                tool_prompt_tokens=metrics["tool_prompt_tokens"],
                traffic_type=metrics["traffic_type"],
            )
            event: dict[str, Any] = {
                **ctx.as_labels(),
                **metrics,
                "pool": self._pool,
                "provider": "vertex",
                "model": model,
                "model_version": getattr(response, "model_version", None),
                "call_kind": call_kind,
                "attempt": attempt,
                "status": status,
                "finish_reason": finish_reason,
                "latency_ms": int((time.perf_counter() - started) * 1000),
                "ttft_ms": ttft_ms,
                "cost_usd": cost,
                "pricing_version": PRICING_VERSION if cost is not None else None,
                "vendor_response_id": getattr(response, "response_id", None),
                "created_at": datetime.now(UTC),
            }
            if operation:
                event["operation"] = operation
            if event.get("correlation_id") is None:
                event["correlation_id"] = get_correlation_id()
            if error is not None:
                event["error_code"] = _error_code(error)
                event["error_message"] = str(error)[:2000]
            record_usage(event)
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("llm.usage.record_failed", error=str(exc))

    async def _call_llm(
        self,
        *,
        model: str,
        prompt: str,
        max_tokens: int = 120,
        response_format: dict[str, Any] | None = None,
        attempt: int = 0,
    ) -> LlmResult | None:
        client = _get_client()
        if client is None:
            return None
        config = _generation_config(max_tokens, 0.1, response_format)
        started = time.perf_counter()
        try:
            response = await client.aio.models.generate_content(
                model=model, contents=prompt, config=config
            )
        except genai_errors.APIError as exc:
            message = str(exc)
            status = getattr(exc, "code", None)
            logger.warning(
                "llm.request_failed",
                model=model,
                status=status,
                error=message[:500],
            )
            lowered = message.lower()
            rate_limited = (
                status == 429 or "quota" in lowered or "resource_exhausted" in lowered
            )
            self._record_usage(
                model=model,
                call_kind="generate",
                attempt=attempt,
                started=started,
                status="rate_limited" if rate_limited else "error",
                error=exc,
            )
            if rate_limited:
                if self._adaptive_rate_limit:
                    raise LlmRateLimitError(message[:300])
                self._mark_quota_exhausted()
                logger.error(
                    "llm.provider_quota_exhausted",
                    model=model,
                    hint="LLM provider quota hit; summaries will be skipped until reset or credits added",
                )
                raise LlmQuotaExhaustedError(message[:300])
            # Retry without JSON-mode if the provider rejects responseMimeType.
            # That is a second billable call, so it records under its own attempt.
            if response_format is not None and "responsemimetype" in lowered:
                return await self._call_llm(
                    model=model,
                    prompt=prompt,
                    max_tokens=max_tokens,
                    response_format=None,
                    attempt=attempt + 1,
                )
            return None
        except Exception as exc:
            logger.warning("llm.request_failed", model=model, error=str(exc))
            self._record_usage(
                model=model,
                call_kind="generate",
                attempt=attempt,
                started=started,
                status="error",
                error=exc,
            )
            return None

        content, finish_reason, _parts, _thought = _response_parts(response)
        self._record_usage(
            model=model,
            call_kind="generate",
            attempt=attempt,
            started=started,
            response=response,
            finish_reason=finish_reason,
        )
        usage = response.usage_metadata
        output_tokens = int((usage.candidates_token_count if usage else 0) or 0)
        return LlmResult(
            text=(content or "").strip(),
            finish_reason=finish_reason,
            output_tokens=output_tokens,
        )

    async def _complete_with_retry(
        self,
        *,
        model: str,
        prompt: str,
        max_tokens: int = 120,
        response_format: dict[str, Any] | None = None,
    ) -> str | None:
        result = await self._complete_detailed(
            model=model,
            prompt=prompt,
            max_tokens=max_tokens,
            response_format=response_format,
        )
        return result.text if result and result.text else None

    async def _complete_detailed(
        self,
        *,
        model: str,
        prompt: str,
        max_tokens: int = 120,
        response_format: dict[str, Any] | None = None,
    ) -> LlmResult | None:
        async with self._semaphore:
            if self._adaptive_rate_limit:
                return await self._complete_detailed_adaptive(
                    model=model,
                    prompt=prompt,
                    max_tokens=max_tokens,
                    response_format=response_format,
                )
            if not await self._acquire():
                logger.warning("llm.rate_limited", model=model, pool=self._pool)
                return None
            for attempt in range(settings.llm_retry_max):
                if self._provider_quota_exhausted:
                    return None
                try:
                    result = await self._call_llm(
                        model=model,
                        prompt=prompt,
                        max_tokens=max_tokens,
                        response_format=response_format,
                        attempt=attempt,
                    )
                except LlmQuotaExhaustedError:
                    return None
                if result is not None and (result.text or result.truncated):
                    return result
                if self._provider_quota_exhausted:
                    return None
                if attempt + 1 < settings.llm_retry_max:
                    await asyncio.sleep(1.5 * (attempt + 1))
        return None

    async def _complete_detailed_adaptive(
        self,
        *,
        model: str,
        prompt: str,
        max_tokens: int = 120,
        response_format: dict[str, Any] | None = None,
    ) -> LlmResult | None:
        if not await self._acquire_with_wait():
            return None
        max_retries = max(1, int(getattr(settings, "enrich_llm_429_max_retries", 6) or 6))
        base = float(getattr(settings, "enrich_llm_429_backoff_base_sec", 2.0) or 2.0)
        cap = float(getattr(settings, "enrich_llm_429_backoff_max_sec", 60.0) or 60.0)
        for attempt in range(max_retries):
            self._maybe_clear_quota_cooldown()
            if self._provider_quota_exhausted:
                delay = min(cap, base * (2**attempt)) * (0.8 + random.random() * 0.4)
                await asyncio.sleep(delay)
                self._maybe_clear_quota_cooldown()
                if self._provider_quota_exhausted:
                    continue
            try:
                result = await self._call_llm(
                    model=model,
                    prompt=prompt,
                    max_tokens=max_tokens,
                    response_format=response_format,
                    attempt=attempt,
                )
            except LlmRateLimitError:
                delay = min(cap, base * (2**attempt)) * (0.8 + random.random() * 0.4)
                logger.info(
                    "llm.rate_limit_backoff",
                    pool=self._pool,
                    attempt=attempt + 1,
                    delay_sec=round(delay, 2),
                )
                await asyncio.sleep(delay)
                continue
            except LlmQuotaExhaustedError:
                self._mark_quota_exhausted()
                delay = min(cap, base * (2**attempt)) * (0.8 + random.random() * 0.4)
                await asyncio.sleep(delay)
                continue
            if result is not None and (result.text or result.truncated):
                return result
            if attempt + 1 < max_retries:
                await asyncio.sleep(1.5 * (attempt + 1))
        return None

    @_labelled(uctx.OP_ENRICH_SYMBOL_SUMMARY)
    async def summarize_symbol(
        self,
        *,
        qualified_name: str,
        signature: str,
        docstring: str | None,
    ) -> str | None:
        model = self._index_model()
        if not model or not _get_client():
            return None

        prompt = (
            "Write one concise technical line (max 25 words) describing this code symbol. "
            "No markdown.\n"
            f"Symbol: {qualified_name}\n"
            f"Signature: {signature}\n"
            f"Docstring: {docstring or 'none'}"
        )

        raw = await self._complete_with_retry(model=model, prompt=prompt)
        return _clip_summary(raw) if raw else None

    def _batch_max_tokens(self, item_count: int) -> int:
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

    @_labelled(uctx.OP_ENRICH_SYMBOL_SUMMARY)
    async def summarize_symbols_batch(
        self,
        items: list[dict[str, str]],
    ) -> dict[str, str]:
        if not items:
            return {}
        model = self._index_model()
        if not model or not _get_client():
            return {}

        expected_ids = {str(item["symbol_id"]) for item in items}
        response_format = {"type": "json_object"}
        max_tokens = self._batch_max_tokens(len(items))
        collected: dict[str, str] = {}

        prompt = self._batch_prompt(items)
        raw = await self._complete_with_retry(
            model=model,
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

    async def complete(
        self,
        prompt: str,
        *,
        max_tokens: int = 120,
        response_format: dict[str, Any] | None = None,
    ) -> str | None:
        model = self._retrieval_model()
        if not model or not _get_client():
            return None

        return await self._complete_with_retry(
            model=model,
            prompt=prompt,
            max_tokens=max_tokens,
            response_format=response_format,
        )

    @_labelled(uctx.OP_RETRIEVAL_OBLIGATIONS)
    async def plan_obligations(self, query: str) -> list[dict[str, Any]]:
        """Decompose a code question into 2–4 generic retrieval obligations.

        Uses the retrieval model. Never invents project-specific APIs or paths.
        """
        q = (query or "").strip()
        if not q:
            return []
        model = self._retrieval_model()
        if not model or not _get_client():
            return []
        prompt = (
            "Break this software codebase question into 2-4 independent searchable "
            "sub-questions (obligations).\n"
            "Each obligation is ONE retrievable concept (a pipeline step, handler, "
            "config surface, or data flow hop).\n"
            "CRITICAL RULES:\n"
            "- Use ONLY concepts and words from the question (plus common domain "
            "words like protocol names).\n"
            "- Do NOT invent identifiers, class names, function names, file paths, "
            "or APIs that are not in the question.\n"
            "- search_terms must be short lowercase tokens or phrases from the "
            "question (e.g. rtmp, hls, transcode, stream key) — never CamelCase APIs.\n"
            "- When the question lists distinct entities joined by OR or either "
            "(e.g. Instagram or AppsFlyer), emit a separate required obligation "
            "for EACH entity with entity-specific search_terms plus shared tail "
            "words from the question.\n"
            "- path_hints must be empty unless the user named a real path.\n"
            "Return ONLY JSON:\n"
            '{"obligations":[{"id":"o1","description":"...","search_terms":["..."],'
            '"required":true}]}\n\n'
            f"Question: {q}"
        )
        raw = await self.complete(
            prompt,
            max_tokens=512,
            response_format={"type": "json_object"},
        )
        if not raw:
            return []
        try:
            data = json.loads(_strip_json_fence(raw))
        except json.JSONDecodeError:
            try:
                raw2 = await self.complete(
                    "Fix into valid JSON with key obligations (array of objects with "
                    f"id, description, search_terms, required).\nRaw:\n{raw[:2000]}",
                    max_tokens=512,
                    response_format={"type": "json_object"},
                )
                data = json.loads(_strip_json_fence(raw2 or "")) if raw2 else {}
            except Exception:
                return []
        if not isinstance(data, dict):
            return []
        rows = data.get("obligations")
        if not isinstance(rows, list):
            return []
        out: list[dict[str, Any]] = []
        for row in rows[:4]:
            if isinstance(row, dict):
                out.append(row)
        return out

    def _contextual_enrichment_model(self) -> str | None:
        if self._pool == "enrich":
            return self._enrich_model()
        model = (getattr(settings, "contextual_enrichment_model", None) or "").strip() or None
        return model or self._retrieval_model()

    @_labelled(uctx.OP_ENRICH_CHUNK_CONTEXT)
    async def generate_chunk_contexts_batch(
        self,
        *,
        file_path: str,
        file_content: str,
        chunks: list[dict[str, Any]],
        _depth: int = 0,
    ) -> dict[str, str]:
        """Return chunk_id -> short retrieval context (one LLM call per batch)."""
        if not chunks:
            return {}
        model = self._contextual_enrichment_model()
        if not model or not _get_client():
            return {}

        max_file_chars = int(
            getattr(settings, "contextual_enrichment_max_file_chars", 8000) or 8000
        )
        lines = []
        for idx, chunk in enumerate(chunks, start=1):
            lines.append(
                f'{idx}. lines={chunk.get("start_line")}-{chunk.get("end_line")}\n'
                f'```\n{(chunk.get("text") or "")[:1200]}\n```'
            )
        prompt = (
            "For each numbered code chunk below, write 1-2 sentences explaining what "
            "the chunk does in the context of the whole file. Focus on behavior, "
            "callers/callees, and pipeline role. Do not invent APIs not visible in "
            "the file.\n"
            'Return one entry per chunk, where "i" is the chunk number shown below.\n'
            f"File: {file_path}\n\n"
            f"File excerpt:\n{file_content[:max_file_chars]}\n\n"
            "Chunks:\n" + "\n\n".join(lines)
        )

        budget = _context_batch_max_tokens(len(chunks))
        result = await self._complete_detailed(
            model=model,
            prompt=prompt,
            max_tokens=budget,
            response_format={"type": "json_schema", "schema": _CHUNK_CONTEXT_SCHEMA},
        )
        by_index, parse_error = _parse_context_payload(
            result.text if result else "", len(chunks)
        )
        truncated = bool(result and result.truncated)

        if (truncated or parse_error) and len(by_index) < len(chunks):
            retry_budget = min(_CONTEXT_MAX_OUTPUT_TOKENS, budget * 2)
            if retry_budget > budget:
                logger.info(
                    "llm.context_batch_retry",
                    file_path=file_path,
                    batch_size=len(chunks),
                    budget=budget,
                    retry_budget=retry_budget,
                    finish_reason=result.finish_reason if result else None,
                    parse_error=parse_error,
                    salvaged=len(by_index),
                )
                retried = await self._complete_detailed(
                    model=model,
                    prompt=prompt,
                    max_tokens=retry_budget,
                    response_format={
                        "type": "json_schema",
                        "schema": _CHUNK_CONTEXT_SCHEMA,
                    },
                )
                retry_map, retry_error = _parse_context_payload(
                    retried.text if retried else "", len(chunks)
                )
                if len(retry_map) > len(by_index):
                    by_index, parse_error = retry_map, retry_error
                    result, truncated = retried, bool(retried and retried.truncated)

        out: dict[str, str] = {}
        for idx, ctx in by_index.items():
            if 1 <= idx <= len(chunks):
                out[str(chunks[idx - 1]["chunk_id"])] = ctx

        if len(out) < len(chunks) and len(chunks) > 1 and _depth < _CONTEXT_MAX_SPLIT_DEPTH:
            missing = [c for c in chunks if str(c["chunk_id"]) not in out]
            mid = len(missing) // 2 or 1
            halves = [missing[:mid], missing[mid:]]
            logger.info(
                "llm.context_batch_split",
                file_path=file_path,
                batch_size=len(chunks),
                recovered=len(out),
                missing=len(missing),
                depth=_depth,
            )
            for half in halves:
                if not half:
                    continue
                out.update(
                    await self.generate_chunk_contexts_batch(
                        file_path=file_path,
                        file_content=file_content,
                        chunks=half,
                        _depth=_depth + 1,
                    )
                )

        if _depth == 0:
            logger.info(
                "llm.context_batch_done",
                file_path=file_path,
                model=model,
                requested=len(chunks),
                matched=len(out),
                budget=budget,
                finish_reason=result.finish_reason if result else None,
                truncated=truncated,
                output_tokens=result.output_tokens if result else 0,
                parse_error=parse_error,
            )
        return out

    async def stream_chat(
        self,
        messages: list[dict[str, str]],
        *,
        max_tokens: int | None = None,
        temperature: float = 0.2,
        meta: dict[str, Any] | None = None,
        emit_reasoning: bool = False,
    ) -> AsyncIterator[str | dict[str, str]]:
        """Yield text deltas for a multi-turn chat completion.

        Reuses the same rate-limit gate as one-shot completions so chat
        streaming can't bypass the existing RPM/concurrency budget.

        When ``meta`` is provided it is filled with ``finish_reason``, ``chars``,
        and ``reasoning`` (the concatenated thought-summary text, if any).

        When ``emit_reasoning`` is True, Gemini's thought summaries are requested
        and each yielded item becomes ``{"type": "text"|"reasoning", "delta": str}``
        instead of a bare string — existing callers must not pass this.
        """
        model = self._primary_model()
        client = _get_client()
        if not model or client is None:
            if meta is not None:
                meta["finish_reason"] = None
                meta["chars"] = 0
            return

        if max_tokens is None:
            max_tokens = int(settings.llm_answer_max_tokens)

        async with self._semaphore:
            if not await self._acquire():
                logger.warning("llm.rate_limited", model=model)
                raise RuntimeError("Rate limited — too many requests to the LLM right now.")

            contents, system_instruction = _messages_to_contents(messages)
            config = types.GenerateContentConfig(
                max_output_tokens=max_tokens,
                temperature=temperature,
                automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            )
            thinking = _thinking_config(
                getattr(settings, "llm_answer_thinking_budget", -1),
                include_thoughts=emit_reasoning,
            )
            if thinking is not None:
                config.thinking_config = thinking
            if system_instruction:
                config.system_instruction = system_instruction

            operation = uctx.resolve_operation(uctx.OP_CHAT_ANSWER)
            yielded_any = False
            finish_reason: str | None = None
            chars = 0
            reasoning_parts: list[str] = []
            for attempt in range(settings.llm_retry_max):
                started = time.perf_counter()
                ttft_ms: int | None = None
                # Vertex reports cumulative usage on each chunk; the last
                # non-null one carries the totals for the whole stream.
                last_usage_chunk: Any = None
                try:
                    stream = await client.aio.models.generate_content_stream(
                        model=model, contents=contents, config=config
                    )
                    async for chunk in stream:
                        if getattr(chunk, "usage_metadata", None) is not None:
                            last_usage_chunk = chunk
                        delta, fr, _parts, thought = _response_parts(chunk)
                        if fr:
                            finish_reason = fr
                        if thought:
                            reasoning_parts.append(thought)
                            if emit_reasoning:
                                yield {"type": "reasoning", "delta": thought}
                                await asyncio.sleep(0)
                        if delta:
                            if not yielded_any:
                                ttft_ms = int((time.perf_counter() - started) * 1000)
                            yielded_any = True
                            chars += len(delta)
                            yield {"type": "text", "delta": delta} if emit_reasoning else delta
                            await asyncio.sleep(0)
                    self._record_usage(
                        model=model,
                        call_kind="stream",
                        attempt=attempt,
                        started=started,
                        response=last_usage_chunk,
                        finish_reason=finish_reason,
                        ttft_ms=ttft_ms,
                        operation=operation,
                    )
                    if meta is not None:
                        meta["finish_reason"] = finish_reason
                        meta["chars"] = chars
                        meta["reasoning"] = "".join(reasoning_parts)
                    logger.info(
                        "llm.stream_done",
                        model=model,
                        finish_reason=finish_reason,
                        chars=chars,
                    )
                    return
                except genai_errors.APIError as exc:
                    logger.warning(
                        "llm.stream_failed", model=model, error=str(exc), attempt=attempt + 1
                    )
                    self._record_usage(
                        model=model,
                        call_kind="stream",
                        attempt=attempt,
                        started=started,
                        response=last_usage_chunk,
                        status="error",
                        error=exc,
                        finish_reason=finish_reason,
                        ttft_ms=ttft_ms,
                        operation=operation,
                    )
                    # A connection can fail before the stream starts or partway
                    # through — only retry the former, since re-issuing the
                    # request after content was already yielded would duplicate it.
                    if yielded_any or attempt + 1 >= settings.llm_retry_max:
                        if meta is not None:
                            meta["finish_reason"] = finish_reason or "error"
                            meta["chars"] = chars
                        raise
                    await asyncio.sleep(1.5 * (attempt + 1))
                except Exception as exc:
                    logger.warning("llm.stream_failed", model=model, error=str(exc))
                    self._record_usage(
                        model=model,
                        call_kind="stream",
                        attempt=attempt,
                        started=started,
                        response=last_usage_chunk,
                        status="error",
                        error=exc,
                        finish_reason=finish_reason,
                        ttft_ms=ttft_ms,
                        operation=operation,
                    )
                    if meta is not None:
                        meta["finish_reason"] = finish_reason or "error"
                        meta["chars"] = chars
                    raise

    async def chat_with_tools(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]],
        max_tokens: int | None = None,
        temperature: float = 0.2,
        tool_choice: str = "auto",
        include_reasoning: bool = False,
    ) -> dict[str, Any] | None:
        """One non-streaming turn with tool-calling enabled.

        Returns {"content", "tool_calls", "finish_reason", "reasoning"} so the
        caller can decide whether the model wants to invoke a tool before
        committing to a (streamed) final answer. ``reasoning`` is Gemini's
        thought-summary text for this turn (only populated when
        ``include_reasoning`` is True), or None.
        """
        model = self._primary_model()
        client = _get_client()
        if not model or client is None:
            return None

        if max_tokens is None:
            max_tokens = int(settings.llm_tool_max_tokens)

        async with self._semaphore:
            if not await self._acquire():
                logger.warning("llm.rate_limited", model=model)
                raise RuntimeError("Rate limited — too many requests to the LLM right now.")

            contents, system_instruction = _messages_to_contents(messages)
            config = types.GenerateContentConfig(
                max_output_tokens=max_tokens,
                temperature=temperature,
                automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
                tools=_tools_to_genai(tools),
                tool_config=_tool_choice_to_config(tool_choice),
            )
            thinking = _thinking_config(
                getattr(settings, "llm_tool_thinking_budget", -1),
                include_thoughts=include_reasoning,
            )
            if thinking is not None:
                config.thinking_config = thinking
            if system_instruction:
                config.system_instruction = system_instruction

            operation = uctx.resolve_operation(uctx.OP_CHAT_TOOL_LOOP)
            response = None
            started = time.perf_counter()
            attempt = 0
            for attempt in range(settings.llm_retry_max):
                started = time.perf_counter()
                try:
                    response = await client.aio.models.generate_content(
                        model=model, contents=contents, config=config
                    )
                    break
                except genai_errors.APIError as exc:
                    logger.warning(
                        "llm.request_failed", model=model, error=str(exc), attempt=attempt + 1
                    )
                    self._record_usage(
                        model=model,
                        call_kind="tools",
                        attempt=attempt,
                        started=started,
                        status="error",
                        error=exc,
                        operation=operation,
                    )
                    if attempt + 1 >= settings.llm_retry_max:
                        raise
                    await asyncio.sleep(1.5 * (attempt + 1))
            assert response is not None

            content, finish_reason, parts, thought = _response_parts(response)
            self._record_usage(
                model=model,
                call_kind="tools",
                attempt=attempt,
                started=started,
                response=response,
                finish_reason=finish_reason,
                operation=operation,
            )
            calls = []
            for i, p in enumerate(parts):
                fc = p.function_call
                if not fc:
                    continue
                calls.append(
                    {
                        "id": f"call_{i}_{fc.name or ''}",
                        "name": fc.name,
                        "arguments": json.dumps(fc.args or {}),
                    }
                )
            logger.info(
                "llm.chat_tools_done",
                model=model,
                finish_reason=finish_reason,
                content_length=len(content or ""),
                tool_call_count=len(calls),
            )
            return {
                "content": content,
                "tool_calls": calls,
                "finish_reason": finish_reason,
                "reasoning": thought,
            }

    @_labelled(uctx.OP_RETRIEVAL_RERANK)
    async def listwise_rerank(
        self,
        query: str,
        candidates: list[dict[str, Any]],
        *,
        timeout_sec: float | None = None,
    ) -> list[str]:
        """Return ordered candidate keys (hit_id/symbol_id/chunk_id) best-first."""
        if not candidates or not self.is_configured():
            return []
        items: list[dict[str, str]] = []
        key_order: list[str] = []
        for i, row in enumerate(candidates[:80]):
            key = str(row.get("hit_id") or row.get("symbol_id") or row.get("chunk_id") or i)
            key_order.append(key)
            preview = (
                str(row.get("chunk_text") or row.get("body_snippet") or row.get("signature") or "")
            )[:220]
            items.append(
                {
                    "id": key,
                    "name": str(row.get("qualified_name") or row.get("name") or ""),
                    "path": str(row.get("file_path") or ""),
                    "kind": str(row.get("kind") or ""),
                    "preview": preview,
                }
            )
        prompt = (
            "You are a code-search reranker. Rank candidates by how well they answer the query.\n"
            "Prefer implementation definitions and constant maps over examples/tests/docs.\n"
            "Return ONLY JSON: {\"ordered_ids\":[\"id1\",\"id2\",...]} using the given ids.\n\n"
            f"Query: {query}\n\nCandidates:\n{json.dumps(items, ensure_ascii=False)}"
        )
        try:
            raw = await asyncio.wait_for(
                self.complete(prompt),
                timeout=timeout_sec or min(12.0, float(settings.llm_timeout_sec)),
            )
        except Exception as exc:
            logger.warning("llm.listwise_timeout", error=str(exc))
            return []
        if not raw:
            return []
        try:
            data = json.loads(_strip_json_fence(raw))
        except json.JSONDecodeError:
            # Repair once
            repair = (
                "Fix this into valid JSON with key ordered_ids (array of strings).\n"
                f"Raw:\n{raw[:2000]}"
            )
            try:
                raw2 = await self.complete(repair)
                data = json.loads(_strip_json_fence(raw2 or "")) if raw2 else {}
            except Exception:
                return []
        ordered = data.get("ordered_ids") if isinstance(data, dict) else None
        if not isinstance(ordered, list):
            return []
        valid = set(key_order)
        out = [str(x) for x in ordered if str(x) in valid]
        return out

    @_labelled(uctx.OP_RETRIEVAL_ANSWERABILITY)
    async def judge_answerability(
        self,
        query: str,
        evidence: list[dict[str, Any]],
        *,
        timeout_sec: float | None = None,
        obligations: list[dict[str, Any]] | None = None,
        pack: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """
        Judge whether evidence can answer the query with citations.
        Returns {answerable, grounded_entities, missing_entities, followup_searches, reason}.
        """
        empty = {
            "answerable": False,
            "grounded_entities": [],
            "missing_entities": [],
            "followup_searches": [],
            "reason": "llm_unavailable",
        }
        # Deterministic fallback first — never treat timeout as "not answerable"
        # when heuristic grounding already looks strong.
        heuristic: dict[str, Any] | None = None
        try:
            from app.intelligence.iterative_retrieval import heuristic_answerability

            heur = heuristic_answerability(query, evidence, pack=pack)
            heuristic = {
                "answerable": bool(getattr(heur, "answerable", False)),
                "grounded_entities": list(getattr(heur, "grounded_entities", []) or []),
                "missing_entities": list(getattr(heur, "missing_entities", []) or []),
                "followup_searches": list(getattr(heur, "followup_searches", []) or []),
                "reason": str(getattr(heur, "reason", "heuristic") or "heuristic"),
            }
        except Exception:
            heuristic = None

        if not self.is_configured():
            return heuristic or empty
        compact = []
        for row in evidence[:16]:
            compact.append(
                {
                    "path": row.get("file_path"),
                    "name": row.get("qualified_name") or row.get("name"),
                    "lines": f"{row.get('start_line')}-{row.get('end_line')}",
                    "text": str(
                        row.get("chunk_text")
                        or row.get("body_snippet")
                        or row.get("text")
                        or row.get("code")
                        or ""
                    )[:400],
                }
            )
        obl_block = ""
        if obligations:
            obl_block = (
                "\nRequired obligations (each must be grounded in evidence; "
                "answerable=false if any missing):\n"
                f"{json.dumps(obligations[:8], ensure_ascii=False)}\n"
            )
        prompt = (
            "You judge whether Prism evidence is sufficient to answer a code question.\n"
            "Use ONLY the evidence. Do not invent files or APIs.\n"
            "Prefer implementation files over docs/README/guides.\n"
            "CRITICAL: followup_searches and missing_entities MUST be searchable "
            "identifiers, file paths, or regex: patterns — NEVER English phrases "
            "(bad: 'DB write operation'; good: 'revoke_token').\n"
            "answerable must be false unless EVERY obligation (if provided) is grounded "
            "by a matching identifier or path in evidence.\n"
            "Return ONLY JSON with keys:\n"
            "answerable (bool), grounded_entities (string[]), missing_entities (string[]),\n"
            "followup_searches (string[] of exact identifiers/paths/regexes to search next),\n"
            "reason (short string).\n\n"
            f"Query: {query}\n"
            f"{obl_block}\n"
            f"Evidence:\n{json.dumps(compact, ensure_ascii=False)}"
        )
        try:
            raw = await asyncio.wait_for(
                self.complete(prompt),
                timeout=timeout_sec
                or float(getattr(settings, "retrieval_answerability_timeout_sec", 30)),
            )
        except Exception as exc:
            logger.warning("llm.answerability_timeout", error=str(exc))
            return _answerability_timeout_fallback(
                heuristic,
                evidence,
                pack=pack,
                empty=empty,
                reason="llm_timeout_heuristic_fallback",
                query=query,
            )
        if not raw:
            return _answerability_timeout_fallback(
                heuristic,
                evidence,
                pack=pack,
                empty=empty,
                reason="llm_empty_heuristic_fallback",
                query=query,
            )
        try:
            data = json.loads(_strip_json_fence(raw))
        except json.JSONDecodeError:
            try:
                raw2 = await self.complete(
                    "Fix into valid JSON with keys answerable, grounded_entities, "
                    f"missing_entities, followup_searches, reason.\nRaw:\n{raw[:2000]}"
                )
                data = json.loads(_strip_json_fence(raw2 or "")) if raw2 else {}
            except Exception:
                return empty
        if not isinstance(data, dict):
            return empty
        from app.context.obligations import sanitize_search_terms

        followups = sanitize_search_terms(
            [str(x) for x in (data.get("followup_searches") or [])], limit=8
        )
        missing = sanitize_search_terms(
            [str(x) for x in (data.get("missing_entities") or [])], limit=12
        )
        # If LLM returned only prose, keep raw missing labels for diagnostics but empty followups.
        if not missing:
            missing = [str(x) for x in (data.get("missing_entities") or []) if str(x).strip()][:12]
        return {
            "answerable": bool(data.get("answerable")),
            "grounded_entities": [str(x) for x in (data.get("grounded_entities") or [])][:12],
            "missing_entities": missing[:12],
            "followup_searches": followups,
            "reason": str(data.get("reason") or "")[:300],
        }


def _evidence_has_impl_def(evidence: list[dict[str, Any]]) -> bool:
    for h in evidence[:12]:
        path = (h.get("file_path") or "").lower()
        kind = (h.get("kind") or "").lower()
        if "/test" in path or "/example" in path or "/demo" in path:
            continue
        if kind in {"function", "method", "class", "constant"} or "definition" in (
            h.get("match_channels") or []
        ):
            return True
        # Hits without kind still count when they look like implementation paths.
        if path.endswith((".go", ".py", ".ts", ".tsx", ".js", ".rs", ".java")) and (
            h.get("qualified_name") or h.get("name") or h.get("chunk_text") or h.get("text")
        ):
            return True
    return False


def _pack_coverage_ratio(pack: dict[str, Any] | None) -> float | None:
    if not pack:
        return None
    coverage = pack.get("coverage") or {}
    ratio = coverage.get("coverage_ratio")
    if isinstance(ratio, (int, float)):
        return float(ratio)
    grounded = coverage.get("grounded_obligations") or []
    uncovered = coverage.get("uncovered_obligations") or []
    total = len(grounded) + len(uncovered)
    if total:
        return len(grounded) / total
    return None


def _answerability_timeout_fallback(
    heuristic: dict[str, Any] | None,
    evidence: list[dict[str, Any]],
    *,
    pack: dict[str, Any] | None,
    empty: dict[str, Any],
    reason: str,
    query: str = "",
) -> dict[str, Any]:
    """On judge timeout/empty: keep heuristic unless distinctive tokens are grounded."""
    from app.intelligence.subject_grounding import subject_grounded

    base = dict(heuristic) if heuristic is not None else dict(empty)
    base["source"] = "heuristic_fallback"
    if subject_grounded(query, list(evidence or [])):
        base["answerable"] = True
        base["reason"] = "judge_timeout_degraded"
        base["followup_searches"] = []
        return base
    base["reason"] = reason
    return base


_gateway: LLMGateway | None = None
_enrich_gateway: LLMGateway | None = None


def get_llm_gateway() -> LLMGateway:
    global _gateway
    if _gateway is None:
        _gateway = LLMGateway(pool="default")
    return _gateway


def get_enrich_llm_gateway() -> LLMGateway:
    global _enrich_gateway
    if _enrich_gateway is None:
        _enrich_gateway = LLMGateway(pool="enrich")
    return _enrich_gateway
