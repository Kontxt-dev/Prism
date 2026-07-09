"""Locator — one Gemini call → structured ChangePlan.

This is the only LLM call in the per-task synthesis pipeline.
Input:  PackedContext (fresh code, symbols, imports, error/ticket signals)
Output: ChangePlan (validated JSON with exact file:symbol:line targets)

If confidence < 0.6, surfaces clarifying_questions instead of emitting targets.
Model routing: Flash for complexity ≤ 2 or small repos; Pro for complex tasks.
"""
from __future__ import annotations

import json

from app.config import settings
from app.core.logging import get_logger
from app.schemas.synthesis import ChangePlan, ChangeTarget, PackedContext

logger = get_logger(__name__)

_SYSTEM_PROMPT = """\
You are a precise code-change planner. You receive a developer's task and \
structured codebase context (real source code, symbol maps, import graph, stack traces).

Your job is to identify EXACTLY which files, functions/classes, and line ranges need to be changed.
Return ONLY valid JSON matching the schema — no prose, no markdown fences.

Rules:
- primary_targets: files that MUST be edited. Keep to 1–4 maximum.
- secondary_targets: files that MAY need small edits (optional but likely).
- read_only: files Cursor should load for context but NOT edit.
- Every target must have a real path from the provided file list.
- line_start and line_end must be plausible given the symbol line info you see.
- instruction must be one sentence, imperative, specific (no vague phrases like "handle this").
- rationale must be one sentence explaining why.
- confidence: 0.0–1.0. Be honest. Low confidence if you cannot pinpoint lines.
- clarifying_questions: only when confidence < 0.6.
- out_of_scope: explicitly list modules NOT to touch.
"""

_OUTPUT_SCHEMA = {
    "goal": "string",
    "approach": "string (2-3 sentences)",
    "primary_targets": [
        {
            "path": "string",
            "symbol_name": "string|null",
            "symbol_kind": "string|null",
            "line_start": "int",
            "line_end": "int",
            "change_type": "edit|create|delete|read_only",
            "instruction": "string",
            "rationale": "string",
        }
    ],
    "secondary_targets": "same schema as primary_targets",
    "read_only": "same schema as primary_targets",
    "test_plan": ["string"],
    "out_of_scope": ["string"],
    "risks": ["string"],
    "confidence": "float 0.0-1.0",
    "clarifying_questions": ["string — only if confidence < 0.6"],
}


def _build_user_message(ctx: PackedContext, scope_policy: dict | None = None) -> str:
    parts: list[str] = []

    parts.append(f"## Task\n{ctx.task}\n")
    parts.append(f"## Task type: {ctx.task_type}\n")

    if ctx.stack:
        langs = ctx.stack.get("languages", {})
        frameworks = ctx.stack.get("frameworks", [])
        parts.append(f"## Stack\nLanguages: {langs}\nFrameworks: {frameworks}\n")

    if scope_policy:
        budget = scope_policy.get("change_budget", {})
        max_files = budget.get("max_files_to_edit", 4)
        refactor = budget.get("refactor_level", "none")
        parts.append(
            f"## Scope constraints\n"
            f"- Max files to edit: {max_files}\n"
            f"- Refactor level: {refactor}\n"
            f"- Must follow existing patterns: {budget.get('must_follow_existing', True)}\n"
        )

    if ctx.error_context:
        ec = ctx.error_context
        parts.append(f"## Error context\nTitle: {ec.title}\nMessage: {ec.message}\n")
        if ec.stack_frames:
            parts.append("Stack frames (in-app):")
            for f in ec.stack_frames:
                if f.in_app:
                    parts.append(f"  {f.path}:{f.line} in {f.function or '?'}")
            parts.append("")

    if ctx.ticket_context:
        tc = ctx.ticket_context
        parts.append(f"## Ticket\n{tc.key or ''} — {tc.title}\n{tc.description[:800]}\n")
        if tc.acceptance_criteria:
            parts.append("Acceptance criteria:")
            for ac in tc.acceptance_criteria:
                parts.append(f"  - {ac}")
            parts.append("")

    hot = ctx.hot_context
    if hot:
        sel = hot.get("selection")
        if sel:
            parts.append(
                f"## User selection\n{sel['path']} lines {sel.get('line_start')}–{sel.get('line_end')}\n"
                f"```\n{sel.get('snippet', '')}\n```\n"
            )
        edits = [e.get("path") for e in hot.get("recent_edits", [])[:5]]
        if edits:
            parts.append(f"## Recently edited files\n{', '.join(edits)}\n")

    parts.append("## Codebase context\n")
    for pf in ctx.files:
        if pf.tier == "graph":
            if pf.graph_edges:
                parts.append(f"### {pf.path} ({pf.language or '?'}) [import graph only]")
                parts.append("\n".join(f"  {e}" for e in pf.graph_edges[:5]))
            continue

        header = f"### {pf.path} ({pf.language or '?'}, domain={pf.domain or '?'})"
        parts.append(header)

        if pf.symbols:
            sym_lines = ", ".join(
                f"{s.name}:{s.kind}:{s.line_start}-{s.line_end}"
                for s in pf.symbols[:10]
            )
            parts.append(f"Matched symbols: {sym_lines}")

        if pf.imports:
            parts.append(f"Imports: {', '.join(pf.imports[:8])}")

        if pf.content:
            parts.append(f"```{pf.language or ''}\n{pf.content}\n```")

        parts.append("")

    parts.append(f"## Required output schema\n```json\n{json.dumps(_OUTPUT_SCHEMA, indent=2)}\n```")

    return "\n".join(parts)


async def locate(
    ctx: PackedContext,
    scope_policy: dict | None = None,
    *,
    model_override: str | None = None,
) -> ChangePlan:
    """Call Gemini to locate exact change targets. Returns a validated ChangePlan."""
    if not settings.google_api_key:
        logger.warning("locator.no_api_key")
        return _empty_plan(ctx.task)

    model = model_override or _choose_model(ctx)
    user_msg = _build_user_message(ctx, scope_policy)

    try:
        import litellm

        response = await litellm.acompletion(
            model=model,
            messages=[
                {"role": "system", "content": _SYSTEM_PROMPT},
                {"role": "user", "content": user_msg},
            ],
            max_tokens=2048,
            temperature=0.1,
            response_format={"type": "json_object"},
            api_key=settings.google_api_key,
        )
        raw = response.choices[0].message.content
        if not raw:
            return _empty_plan(ctx.task)

        return _parse_response(raw, ctx.task)

    except Exception as exc:
        logger.error("locator.llm_error", error=str(exc))
        return _empty_plan(ctx.task)


def _choose_model(ctx: PackedContext) -> str:
    """Route to Flash for simple tasks, Pro for complex."""
    tier1_count = sum(1 for pf in ctx.files if pf.tier == "full")
    if tier1_count >= 4 or ctx.total_tokens > 15000:
        return settings.locator_pro_model
    return settings.summarizer_model  # Flash by default


def _parse_response(raw: str, task: str) -> ChangePlan:
    try:
        data = json.loads(raw.strip())
        primary = [_parse_target(t) for t in data.get("primary_targets", [])]
        secondary = [_parse_target(t) for t in data.get("secondary_targets", [])]
        read_only = [_parse_target(t) for t in data.get("read_only", [])]

        return ChangePlan(
            goal=data.get("goal", task[:200]),
            approach=data.get("approach", ""),
            primary_targets=[t for t in primary if t is not None],
            secondary_targets=[t for t in secondary if t is not None],
            read_only=[t for t in read_only if t is not None],
            test_plan=data.get("test_plan", []),
            out_of_scope=data.get("out_of_scope", []),
            risks=data.get("risks", []),
            confidence=float(data.get("confidence", 0.5)),
            clarifying_questions=data.get("clarifying_questions", []),
        )
    except Exception as exc:
        logger.warning("locator.parse_error", error=str(exc), raw=raw[:200])
        return _empty_plan(task)


def _parse_target(t: dict) -> ChangeTarget | None:
    try:
        return ChangeTarget(
            path=t["path"],
            symbol_name=t.get("symbol_name"),
            symbol_kind=t.get("symbol_kind"),
            line_start=int(t.get("line_start", 0)),
            line_end=int(t.get("line_end", 0)),
            change_type=t.get("change_type", "edit"),
            instruction=t.get("instruction", ""),
            rationale=t.get("rationale", ""),
        )
    except Exception:
        return None


def _empty_plan(task: str) -> ChangePlan:
    return ChangePlan(
        goal=task[:200],
        approach="Could not locate change targets. Review manually.",
        confidence=0.0,
        clarifying_questions=["Which file or function should be changed?"],
    )
