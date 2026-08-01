"""LLM call policy for the control-plane hot path — skip when rules are enough."""

from __future__ import annotations

from app.schemas.task_intent import BlastRadius, TaskIntent, TaskKind

# High-confidence rule triage → no intent LLM refine.
INTENT_LLM_MIN_CONF = 0.75


def should_call_intent_llm(intent: TaskIntent) -> bool:
    """Call LLM refine only when rule confidence is weak."""
    return float(intent.confidence) < INTENT_LLM_MIN_CONF


def should_call_spec_llm(intent: TaskIntent) -> bool:
    """Architect/spec LLM for implement/refactor/test medium|big (and weak fix)."""
    if intent.kind in {TaskKind.LOCATE, TaskKind.EXPLAIN, TaskKind.DOCS, TaskKind.CHORE}:
        return False
    if intent.kind == TaskKind.FIX and intent.blast_radius == BlastRadius.TINY:
        return False
    if intent.kind in {TaskKind.IMPLEMENT_NEW, TaskKind.REFACTOR}:
        # Always for medium+ (dense architect plan)
        return intent.blast_radius in {BlastRadius.MEDIUM, BlastRadius.BIG}
    if intent.kind == TaskKind.TEST:
        return intent.blast_radius in {BlastRadius.MEDIUM, BlastRadius.BIG}
    if intent.kind == TaskKind.FIX and intent.blast_radius == BlastRadius.BIG:
        return True
    return False


def should_skip_answerability_judge(
    *,
    intent: TaskIntent | None,
    query_class: str | None,
    confidence: float,
    knobs_skip: bool = False,
) -> bool:
    """Skip LLM answerability for confident identifier locate / tiny fix."""
    if knobs_skip and confidence >= 0.7:
        return True
    if intent is None:
        return False
    if intent.kind == TaskKind.LOCATE and confidence >= 0.7:
        return True
    if (
        intent.kind == TaskKind.FIX
        and intent.blast_radius == BlastRadius.TINY
        and confidence >= 0.75
    ):
        return True
    qc = (query_class or "").lower()
    if qc == "identifier" and confidence >= 0.7:
        return True
    return False
