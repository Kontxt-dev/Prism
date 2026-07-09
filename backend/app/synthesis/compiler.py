"""Prompt Compiler — deterministic template → paste-ready output.

Zero LLM calls. Takes a validated ChangePlan + PackedContext and renders
the final user-facing prompt in the requested format.

Formats:
  cursor   — Uses @file path notation, mentions line ranges explicitly
  claude   — Markdown with file:line anchors
  generic  — Clean markdown, tool-agnostic
"""
from __future__ import annotations

from app.schemas.synthesis import ChangePlan, ChangeTarget, PackedContext

_CHANGE_TYPE_VERBS = {
    "edit": "Edit",
    "create": "Create",
    "delete": "Delete",
    "read_only": "Reference",
}


def compile_prompt(
    plan: ChangePlan,
    ctx: PackedContext,
    output_format: str = "cursor",
) -> str:
    """Render a ChangePlan + PackedContext into a paste-ready prompt string."""
    if output_format == "cursor":
        return _compile_cursor(plan, ctx)
    elif output_format == "claude":
        return _compile_claude(plan, ctx)
    else:
        return _compile_generic(plan, ctx)


def _compile_cursor(plan: ChangePlan, ctx: PackedContext) -> str:
    lines: list[str] = []

    lines.append(f"## Goal\n{plan.goal}\n")
    lines.append(f"## Approach\n{plan.approach}\n")

    # Scope constraints from stack
    stack = ctx.stack
    frameworks = stack.get("frameworks", [])
    if frameworks:
        lines.append(f"## Stack context\n{', '.join(frameworks)}\n")

    # Primary changes
    if plan.primary_targets:
        lines.append("## Primary changes (must implement)\n")
        for i, t in enumerate(plan.primary_targets, 1):
            verb = _CHANGE_TYPE_VERBS.get(t.change_type, "Edit")
            sym = f" — `{t.symbol_name}`" if t.symbol_name else ""
            line_range = f" (lines {t.line_start}–{t.line_end})" if t.line_start else ""
            lines.append(f"### {i}. `{t.path}`{sym}{line_range}")
            lines.append(f"**Action:** {verb}")
            lines.append(f"**Instruction:** {t.instruction}")
            lines.append(f"**Why:** {t.rationale}")
            lines.append("")

    # Secondary changes
    if plan.secondary_targets:
        lines.append("## Secondary changes (likely needed)\n")
        for i, t in enumerate(plan.secondary_targets, 1):
            verb = _CHANGE_TYPE_VERBS.get(t.change_type, "Edit")
            sym = f" — `{t.symbol_name}`" if t.symbol_name else ""
            line_range = f" (lines {t.line_start}–{t.line_end})" if t.line_start else ""
            lines.append(f"### {i}. `{t.path}`{sym}{line_range}")
            lines.append(f"**Action:** {verb}")
            lines.append(f"**Instruction:** {t.instruction}")
            lines.append("")

    # Read-only context
    if plan.read_only:
        lines.append("## Reference only (do NOT edit)\n")
        for t in plan.read_only:
            sym = f" — `{t.symbol_name}`" if t.symbol_name else ""
            line_range = f" lines {t.line_start}–{t.line_end}" if t.line_start else ""
            lines.append(f"- `{t.path}`{sym}{line_range}: {t.instruction}")
        lines.append("")

    # Explicit out of scope
    if plan.out_of_scope:
        lines.append("## Do NOT touch\n")
        for item in plan.out_of_scope:
            lines.append(f"- {item}")
        lines.append("")

    # Scope / style guard
    lines.append("## Constraints\n")
    lines.append("- Match existing code style and patterns in this repo")
    if ctx.stack.get("must_follow_existing", True):
        lines.append("- Do not introduce new architecture layers or dependencies")
    if plan.risks:
        lines.append("\n**Risks to watch:**")
        for r in plan.risks:
            lines.append(f"- {r}")
    lines.append("")

    # Verification
    if plan.test_plan:
        lines.append("## Verification\n")
        for step in plan.test_plan:
            lines.append(f"- {step}")
        lines.append("")

    return "\n".join(lines).strip()


def _compile_claude(plan: ChangePlan, ctx: PackedContext) -> str:
    """Claude code / API format — slightly more verbose with file:line anchors."""
    lines: list[str] = []
    lines.append(f"# Task: {plan.goal}\n")
    lines.append(f"## Context\n{plan.approach}\n")

    if plan.primary_targets:
        lines.append("## Files to change\n")
        for t in plan.primary_targets:
            sym = f"→ `{t.symbol_name}`" if t.symbol_name else ""
            lines.append(f"**`{t.path}:{t.line_start}`** {sym}")
            lines.append(f"> {t.instruction}")
            lines.append(f"> *Reason:* {t.rationale}\n")

    for t in plan.secondary_targets:
        sym = f"→ `{t.symbol_name}`" if t.symbol_name else ""
        lines.append(f"**`{t.path}:{t.line_start}`** {sym} *(secondary)*")
        lines.append(f"> {t.instruction}\n")

    if plan.read_only:
        lines.append("## Read for context only\n")
        for t in plan.read_only:
            lines.append(f"- `{t.path}:{t.line_start}` — {t.instruction}")
        lines.append("")

    if plan.out_of_scope:
        lines.append("## Do not touch\n")
        for item in plan.out_of_scope:
            lines.append(f"- {item}")
        lines.append("")

    if plan.test_plan:
        lines.append("## After implementing\n")
        for step in plan.test_plan:
            lines.append(f"- {step}")

    return "\n".join(lines).strip()


def _compile_generic(plan: ChangePlan, ctx: PackedContext) -> str:
    """Tool-agnostic markdown."""
    lines: list[str] = []
    lines.append(f"# {plan.goal}\n")
    lines.append(f"{plan.approach}\n")

    if plan.primary_targets:
        lines.append("## Changes\n")
        for i, t in enumerate(plan.primary_targets + plan.secondary_targets, 1):
            tag = "" if i <= len(plan.primary_targets) else " (secondary)"
            sym = f" in `{t.symbol_name}`" if t.symbol_name else ""
            lines.append(f"{i}. **`{t.path}`{sym}{tag}** (L{t.line_start}–{t.line_end})")
            lines.append(f"   {t.instruction}")
            lines.append("")

    if plan.test_plan:
        lines.append("## Test\n")
        for step in plan.test_plan:
            lines.append(f"- {step}")

    return "\n".join(lines).strip()
