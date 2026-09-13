"""Code templates for Chat seed and Enhance draft. Optional one LLM polish."""

from __future__ import annotations

from app.observability import usage_context as uctx
from app.project_eval.llm import LlmBudget, complete_json
from app.project_eval.schemas import FindingDraft

_CHAT_SCHEMA = {
    "type": "object",
    "properties": {"text": {"type": "string"}},
    "required": ["text"],
}


def chat_seed(draft: FindingDraft, finding_id: str) -> str:
    evidence = draft.evidence[0] if draft.evidence else None
    loc = f"{evidence.path}:{evidence.start_line}" if evidence else "(no span)"
    return (
        f"Eval finding `{finding_id}`\n"
        f"Title: {draft.title}\n"
        f"Area: {draft.area}  Severity: {draft.severity}  Verdict: {draft.verdict}\n"
        f"Location: {loc}\n\n"
        f"{draft.body}\n\n"
        f"How to verify: {draft.how_to_verify}\n\n"
        "Cross-question this finding; do not widen to the whole repo."
    )


def enhance_draft(draft: FindingDraft) -> str:
    evidence_lines = []
    for span in draft.evidence[:5]:
        evidence_lines.append(f"- {span.path}:{span.start_line}-{span.end_line}")
    return (
        f"Goal: fix this eval finding without claiming done until verified.\n"
        f"Title: {draft.title}\n"
        f"Area: {draft.area}\n\n"
        f"{draft.body}\n\n"
        f"Evidence:\n" + "\n".join(evidence_lines) + "\n\n"
        f"Do not call done until: {draft.how_to_verify}"
    )[:8000]


def enhance_multi(drafts: list[FindingDraft]) -> str:
    parts = [f"{len(drafts)} findings"]
    for draft in drafts:
        parts.append(enhance_draft(draft))
    return ("\n\n---\n\n".join(parts))[:8000]


async def polish_once(
    text: str,
    *,
    budget: LlmBudget,
    user_id: str | None,
    project_id: str | None,
    correlation_id: str | None,
) -> str:
    data = await complete_json(
        "Rewrite this eval handoff more clearly. Keep every path:line and how_to_verify. "
        "Do not add new claims.\n\n" + text[:6000],
        schema=_CHAT_SCHEMA,
        operation=uctx.OP_EVAL_WRITER,
        budget=budget,
        user_id=user_id,
        project_id=project_id,
        correlation_id=correlation_id,
        max_tokens=1024,
    )
    polished = str(data.get("text") or "").strip()
    return polished[:8000] if polished else text
