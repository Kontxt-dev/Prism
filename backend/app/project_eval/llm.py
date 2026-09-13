"""LLM helper: temperature 0 + json_schema. Budget-aware."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from app.core.logging import get_logger
from app.infrastructure.llm_gateway import get_llm_gateway
from app.observability.usage_context import usage_scope

logger = get_logger(__name__)


@dataclass
class LlmBudget:
    remaining: int
    used: int = 0
    cancelled: bool = False

    def take(self, n: int = 1) -> bool:
        if self.cancelled or self.remaining < n:
            return False
        self.remaining -= n
        self.used += n
        return True


def parse_json_object(raw: str | None) -> dict[str, Any]:
    if not raw:
        return {}
    text = raw.strip()
    if text.startswith("```"):
        text = text.strip("`")
        if "\n" in text:
            text = text.split("\n", 1)[1]
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}")
        if start >= 0 and end > start:
            try:
                data = json.loads(text[start : end + 1])
            except json.JSONDecodeError:
                return {}
        else:
            return {}
    return data if isinstance(data, dict) else {}


async def complete_json_with_tools(
    prompt: str,
    *,
    schema: dict[str, Any],
    operation: str,
    budget: LlmBudget,
    user_id: str | None,
    project_id: str | None,
    correlation_id: str | None,
    query_service: Any | None = None,
    project_uuid: Any | None = None,
    overlay_project_id: Any | None = None,
    max_tokens: int = 4096,
) -> dict[str, Any]:
    """Optional bounded tool rounds, then json_schema findings."""
    from uuid import UUID

    from app.config import settings
    from app.project_eval.tools import EVAL_TOOLS, dispatch_eval_tool

    if query_service is None or project_uuid is None:
        return await complete_json(
            prompt,
            schema=schema,
            operation=operation,
            budget=budget,
            user_id=user_id,
            project_id=project_id,
            correlation_id=correlation_id,
            max_tokens=max_tokens,
        )
    gateway = get_llm_gateway()
    messages: list[dict[str, Any]] = [
        {
            "role": "system",
            "content": (
                "You may call tools for identifiers already in the candidate pack. "
                "Do not search for a regex of bugs. Then return JSON findings."
            ),
        },
        {"role": "user", "content": prompt},
    ]
    observations: list[str] = []
    pid = project_uuid if isinstance(project_uuid, UUID) else UUID(str(project_uuid))
    overlay = None
    if overlay_project_id:
        overlay = (
            overlay_project_id
            if isinstance(overlay_project_id, UUID)
            else UUID(str(overlay_project_id))
        )
    rounds = max(0, int(settings.project_eval_stage_tool_rounds))
    for _ in range(rounds):
        if budget.cancelled or not budget.take(1):
            break
        with usage_scope(
            operation=operation,
            user_id=user_id,
            project_id=project_id,
            correlation_id=correlation_id,
            billing_actor="user",
        ):
            try:
                result = await gateway.chat_with_tools(
                    messages,
                    tools=EVAL_TOOLS,
                    temperature=float(settings.project_eval_llm_temperature),
                    max_tokens=2048,
                )
            except Exception as exc:
                logger.warning("project_eval.tools_failed", error=str(exc))
                break
        if not result:
            break
        calls = result.get("tool_calls") or []
        if not calls:
            parsed = parse_json_object(result.get("content"))
            if parsed:
                return parsed
            break
        messages.append(
            {
                "role": "assistant",
                "content": result.get("content") or "",
                "tool_calls": [
                    {
                        "id": c.get("id"),
                        "function": {
                            "name": c.get("name"),
                            "arguments": c.get("arguments") or "{}",
                        },
                    }
                    for c in calls
                    if isinstance(c, dict)
                ],
            }
        )
        for call in calls:
            if not isinstance(call, dict):
                continue
            try:
                args = json.loads(call.get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {}
            if not isinstance(args, dict):
                args = {}
            text = await dispatch_eval_tool(
                query_service,
                project_id=pid,
                overlay_project_id=overlay,
                name=str(call.get("name") or ""),
                arguments=args,
            )
            observations.append(text[:4000])
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call.get("id"),
                    "content": text[:4000],
                }
            )
    extra = ""
    if observations:
        extra = "\n\nTool observations:\n" + "\n---\n".join(observations[-8:])
    return await complete_json(
        prompt + extra,
        schema=schema,
        operation=operation,
        budget=budget,
        user_id=user_id,
        project_id=project_id,
        correlation_id=correlation_id,
        max_tokens=max_tokens,
    )


async def complete_json(
    prompt: str,
    *,
    schema: dict[str, Any],
    operation: str,
    budget: LlmBudget,
    user_id: str | None,
    project_id: str | None,
    correlation_id: str | None,
    max_tokens: int = 4096,
) -> dict[str, Any]:
    if budget.cancelled or not budget.take(1):
        return {}
    gateway = get_llm_gateway()
    with usage_scope(
        operation=operation,
        user_id=user_id,
        project_id=project_id,
        correlation_id=correlation_id,
        billing_actor="user",
    ):
        try:
            raw = await gateway.complete(
                prompt,
                max_tokens=max_tokens,
                response_format={"type": "json_schema", "schema": schema},
            )
        except Exception as exc:
            logger.warning("project_eval.llm_failed", operation=operation, error=str(exc))
            return {}
    data = parse_json_object(raw)
    if data:
        return data
    # json_schema unsupported on some models — retry as json_object once.
    if not budget.take(1):
        return {}
    with usage_scope(
        operation=operation,
        user_id=user_id,
        project_id=project_id,
        correlation_id=correlation_id,
        billing_actor="user",
    ):
        try:
            raw = await gateway.complete(
                prompt + "\nReturn JSON only.",
                max_tokens=max_tokens,
                response_format={"type": "json_object"},
            )
        except Exception:
            return {}
    return parse_json_object(raw)
