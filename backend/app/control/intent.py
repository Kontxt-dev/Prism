"""TaskIntent triage — hybrid rules + optional structured LLM."""

from __future__ import annotations

import json
import logging
import re
from typing import Any

from app.schemas.task_intent import (
    BlastRadius,
    ModelTier,
    TaskIntent,
    TaskKind,
)

logger = logging.getLogger(__name__)

# Marketing fluff / filler stripped before triage for phrasing stability
_FLUFF = re.compile(
    r"\b("
    r"please|kindly|just|really|basically|simply|quickly|"
    r"production[- ]?ready|enterprise[- ]?grade|best[- ]?in[- ]?class|"
    r"seamless(ly)?|robust|scalable|world[- ]?class|next[- ]?gen(eration)?|"
    r"cutting[- ]?edge|state[- ]?of[- ]?the[- ]?art|awesome|amazing|"
    r"make sure to|be sure to|i want you to|can you|could you|would you|"
    r"help me|for me|thanks|thank you"
    r")\b",
    re.I,
)
_CAPABILITY = re.compile(
    r"\b("
    r"slack|pagerduty|webhook|webhooks|http|httpx|outbound|"
    r"alert|alerts|notify|notification|notifications|"
    r"oauth|sso|saml|webhook|kafka|pubsub|queue|"
    r"realtime|real[- ]time|event|events|integration|integrations|"
    r"api|rest|graphql|grpc|metric|metrics|prometheus|"
    r"auth|consent|revoke|enforcement|token"
    r")\b",
    re.I,
)


def normalize_phrasing(query: str) -> str:
    """Strip fluff; collapse whitespace for stable triage across phrasings."""
    q = (query or "").strip()
    q = _FLUFF.sub(" ", q)
    q = re.sub(r"\s+", " ", q).strip()
    return q or (query or "").strip()


def extract_capabilities(query: str) -> list[str]:
    found = sorted({m.group(0).lower() for m in _CAPABILITY.finditer(query or "")})
    return found


def capability_query_boost(query: str) -> str:
    """Append extracted capabilities so retrieval sees stable tokens."""
    caps = extract_capabilities(query)
    if not caps:
        return query
    base = normalize_phrasing(query)
    return f"{base} {' '.join(caps)}"


_IMPLEMENT = re.compile(
    r"\b(add|create|implement|build|new feature|introduce|scaffold|wire up|support)\b",
    re.I,
)
_FIX = re.compile(
    r"\b(fix|bug|broken|error|crash|regress|doesn'?t work|failing|hotfix|patch)\b",
    re.I,
)
_LOCATE = re.compile(
    r"\b(where|find|locate|which file|who owns|look up|show me)\b",
    re.I,
)
_EXPLAIN = re.compile(
    r"\b(how does|explain|what is|why does|walk through|understand)\b",
    re.I,
)
_REFACTOR = re.compile(
    r"\b(refactor|cleanup|clean up|rename|extract|reorganize|simplify)\b",
    re.I,
)
_TEST = re.compile(
    r"\b(tests?|unit tests?|integration tests?|coverage|pytest|jest)\b",
    re.I,
)
_DOCS = re.compile(
    r"\b(docs?|readme|document|changelog|comment)\b",
    re.I,
)
_CHORE = re.compile(
    r"\b(chore|bump|upgrade|lint|format|ci|deps?|dependency)\b",
    re.I,
)
_BIG = re.compile(
    r"\b(rewrite|migrate|architecture|entire|all of|across (the )?repo|multi[- ]module)\b",
    re.I,
)
_TINY = re.compile(
    r"\b(typo|one[- ]line|rename var|small|quick|nit)\b",
    re.I,
)


def _rule_triage(query: str) -> TaskIntent:
    raw = (query or "").strip()
    q = normalize_phrasing(raw)
    caps = extract_capabilities(raw)
    kind = TaskKind.EXPLAIN
    conf = 0.55
    assumptions: list[str] = []
    unknowns: list[str] = ["? exact acceptance criteria if not stated"]

    # Feature-spec prose (e.g. risk scoring…) without Implement verb → still implement
    _FEATURE_SPEC = re.compile(
        r"\b(score|scoring|compute|adaptive|policies|policy|allow|deny|"
        r"require consent|auto-allow|nuanced|from metadata)\b",
        re.I,
    )
    feature_spec = bool(
        _FEATURE_SPEC.search(raw)
        and not _LOCATE.search(q)
        and not _EXPLAIN.search(q)
        and not _FIX.search(q)
    )

    if _FIX.search(q):
        kind = TaskKind.FIX
        conf = 0.82
        assumptions.append("Reproduce from stated symptoms; prefer minimal patch")
    elif (_IMPLEMENT.search(q) or feature_spec) and not _LOCATE.search(q):
        kind = TaskKind.IMPLEMENT_NEW
        conf = 0.8 if _IMPLEMENT.search(q) else 0.72
        assumptions.append("Follow existing patterns in nearest similar feature")
        if caps:
            assumptions.append(f"Capability focus: {', '.join(caps[:6])}")
        if feature_spec and not _IMPLEMENT.search(q):
            assumptions.append("Interpreted as implement from feature-spec prose")
    elif _REFACTOR.search(q):
        kind = TaskKind.REFACTOR
        conf = 0.78
        assumptions.append("Preserve behavior unless asked otherwise")
    elif _TEST.search(q) and not _FIX.search(q):
        kind = TaskKind.TEST
        conf = 0.75
        assumptions.append("Match project test framework and style")
    elif _DOCS.search(q) and not _IMPLEMENT.search(q):
        kind = TaskKind.DOCS
        conf = 0.72
    elif _CHORE.search(q):
        kind = TaskKind.CHORE
        conf = 0.7
    elif _LOCATE.search(q):
        kind = TaskKind.LOCATE
        conf = 0.85
        assumptions.append("Answer from retrieved evidence only")
        unknowns = []
    elif _EXPLAIN.search(q):
        kind = TaskKind.EXPLAIN
        conf = 0.75
        assumptions.append("Answer from retrieved evidence only")

    if _BIG.search(q) or (kind == TaskKind.IMPLEMENT_NEW and len(caps) >= 3):
        blast = BlastRadius.BIG
        tier = ModelTier.STRONG
    elif _TINY.search(q) or kind in {TaskKind.LOCATE, TaskKind.CHORE, TaskKind.DOCS}:
        blast = BlastRadius.TINY
        tier = ModelTier.CHEAP
    elif kind == TaskKind.FIX:
        blast = BlastRadius.TINY if len(q) < 80 else BlastRadius.MEDIUM
        tier = ModelTier.BALANCED
    elif kind == TaskKind.IMPLEMENT_NEW:
        blast = BlastRadius.MEDIUM if len(q) < 160 else BlastRadius.BIG
        tier = ModelTier.STRONG if blast == BlastRadius.BIG else ModelTier.BALANCED
    else:
        blast = BlastRadius.MEDIUM
        tier = ModelTier.BALANCED

    needs_grill = conf < 0.55 and blast == BlastRadius.BIG
    grill: list[str] = []
    if needs_grill:
        grill = [
            "What is the single primary user outcome?",
            "Which surfaces must change (API / UI / agent / all)?",
            "Hard constraints or out-of-scope areas?",
        ]
        unknowns.append("? user must clarify before large blast")

    return TaskIntent(
        kind=kind,
        blast_radius=blast,
        needs_grill=needs_grill,
        assumptions=assumptions,
        unknowns=unknowns,
        suggested_model_tier=tier,
        confidence=conf,
        grill_questions=grill,
    )


async def triage_intent(
    query: str,
    *,
    llm: Any | None = None,
) -> TaskIntent:
    """Classify task intent. Rules first; optional LLM refine when available."""
    base = _rule_triage(normalize_phrasing(query) or query)
    if llm is None or not hasattr(llm, "complete"):
        return base

    prompt = (
        "Classify this coding task. Reply ONLY with JSON keys: "
        "kind (locate|explain|fix|implement_new|refactor|test|docs|chore), "
        "blast_radius (tiny|medium|big), confidence (0-1), "
        "assumptions (string array), unknowns (string array, use ? prefix), "
        "suggested_model_tier (cheap|balanced|strong).\n\n"
        f"Task: {query[:1200]}"
    )
    try:
        raw = await llm.complete(prompt)
        if not raw:
            return base
        text = raw.strip()
        if text.startswith("```"):
            text = re.sub(r"^```(?:json)?\s*", "", text)
            text = re.sub(r"\s*```$", "", text)
        data = json.loads(text)
        kind = TaskKind(str(data.get("kind", base.kind.value)))
        blast = BlastRadius(str(data.get("blast_radius", base.blast_radius.value)))
        conf = float(data.get("confidence", base.confidence))
        conf = max(0.0, min(1.0, conf))
        assumptions = list(data.get("assumptions") or base.assumptions)
        unknowns = list(data.get("unknowns") or base.unknowns)
        tier = ModelTier(str(data.get("suggested_model_tier", base.suggested_model_tier.value)))
        needs_grill = conf < 0.55 and blast == BlastRadius.BIG
        grill = base.grill_questions if needs_grill else []
        if needs_grill and not grill:
            grill = [
                "What is the single primary user outcome?",
                "Which surfaces must change?",
                "Hard constraints?",
            ]
        return TaskIntent(
            kind=kind,
            blast_radius=blast,
            needs_grill=needs_grill,
            assumptions=assumptions,
            unknowns=unknowns,
            suggested_model_tier=tier,
            confidence=conf,
            grill_questions=grill,
        )
    except Exception as exc:  # noqa: BLE001 — fail-open to rules
        logger.debug("intent LLM triage failed: %s", exc)
        return base
