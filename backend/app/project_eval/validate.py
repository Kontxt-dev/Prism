"""Adversarial validator: sees re-read window + one-sentence claim only."""

from __future__ import annotations

from typing import Any

from app.observability import usage_context as uctx
from app.project_eval.llm import LlmBudget, complete_json
from app.project_eval.schemas import VALIDATOR_JSON_SCHEMA, FindingDraft
from app.project_eval.sources import window_lines
from app.project_eval.verify import snippet_is_elided


async def validate_findings(
    drafts: list[FindingDraft],
    *,
    source_by_path: dict[str, str],
    budget: LlmBudget,
    user_id: str | None,
    project_id: str | None,
    correlation_id: str | None,
    false_positive_notes: list[str],
    max_findings: int,
) -> list[tuple[FindingDraft, str | None]]:
    """Return (draft, validator_verdict). Remainder stays unknown."""
    head = drafts[: max(0, max_findings)]
    rest = drafts[len(head) :]
    if not head:
        return [(d, None) for d in rest]

    claims: list[str] = []
    for i, draft in enumerate(head):
        span = draft.evidence[0] if draft.evidence else None
        window = ""
        if span:
            source = source_by_path.get(span.path, "")
            window = window_lines(source, span.start_line, span.end_line)
            if snippet_is_elided(span.snippet):
                window = ""
        claim = draft.title.strip().split("\n")[0][:200]
        claims.append(
            f"[{i}] claim: {claim}\nwindow:\n{window[:1500] or '(empty — drop)'}"
        )

    notes = "\n".join(f"- {n}" for n in false_positive_notes[:12])
    prompt = (
        "Disprove this. You are an adversarial reviewer. "
        "If the lines do not show the claim, drop (keep=false, verdict=unknown). "
        "You see only the re-read window and a one-sentence claim — not the specialist essay.\n"
        f"Recent false_positive notes for this project:\n{notes or '(none)'}\n\n"
        + "\n\n".join(claims)
    )
    data = await complete_json(
        prompt,
        schema=VALIDATOR_JSON_SCHEMA,
        operation=uctx.OP_EVAL_VALIDATE,
        budget=budget,
        user_id=user_id,
        project_id=project_id,
        correlation_id=correlation_id,
    )
    by_index: dict[int, dict[str, Any]] = {}
    for row in data.get("decisions") or []:
        if isinstance(row, dict) and "index" in row:
            by_index[int(row["index"])] = row

    out: list[tuple[FindingDraft, str | None]] = []
    for i, draft in enumerate(head):
        row = by_index.get(i)
        if not row or not row.get("keep"):
            out.append((draft, "unknown"))
            continue
        verdict = row.get("verdict") or "unknown"
        if verdict not in {"fail", "unknown"}:
            verdict = "unknown"
        out.append((draft, verdict))
    for draft in rest:
        out.append((draft, None))
    return out
