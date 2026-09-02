"""Ask-or-Assume critic: ScoreOnto → ReRank → GatePrune. Must not search."""

from __future__ import annotations

from typing import Any

from app.planning.ledger import PlanningLedger

_REPO_DECIDED_HINTS = (
    "fastapi",
    "flask",
    "django",
    "express",
    "next.js",
    "pytest",
    "vitest",
)

_UNANSWERABLE = (
    "symbol",
    "function name",
    "class name",
    "line number",
    "internal identifier",
)


def score_onto(ledger: PlanningLedger) -> list[dict[str, Any]]:
    """Candidate concerns from design_diff.diverge + missing layers + low-confidence inferences."""
    candidates: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add(concern: str, *, splits: bool, why: str, source: str, gain: float) -> None:
        key = concern.strip().lower()
        if not key or key in seen:
            return
        seen.add(key)
        candidates.append(
            {
                "id": f"c{len(candidates)+1}",
                "concern": concern,
                "splits_designs": splits,
                "why_blocking": why,
                "source": source,
                "gain": gain,
            }
        )

    designs = ledger.task_ledger.get("competing_designs") or {}
    a_files = {str(p) for p in ((designs.get("A") or {}).get("files") or []) if p}
    b_files = {str(p) for p in ((designs.get("B") or {}).get("files") or []) if p}
    delta = len(a_files ^ b_files)
    for item in (ledger.task_ledger.get("design_diff") or {}).get("diverge") or []:
        add(
            str(item),
            splits=True,
            why="Designs A and B disagree",
            source="design_diff",
            gain=1.0 + min(0.5, delta / 4.0),
        )
    for existing in ledger.task_ledger.get("open_decisions") or []:
        add(
            str(existing.get("concern") or existing.get("id") or ""),
            splits=bool(existing.get("splits_designs", True)),
            why=str(existing.get("why_blocking") or "open decision"),
            source="ledger",
            gain=0.9,
        )
        if existing.get("id"):
            candidates[-1]["id"] = str(existing["id"])
    coverage = ledger.task_ledger.get("layer_coverage") or {}
    for layer, row in coverage.items():
        if str((row or {}).get("state") or "") == "missing":
            add(
                f"{layer} placement",
                splits=True,
                why=str((row or {}).get("reason") or "layer missing"),
                source="layer",
                gain=0.8,
            )
    for inf in ledger.task_ledger.get("inferences") or []:
        conf = float(inf.get("confidence") or 0)
        if conf < 0.85:
            add(
                str(inf.get("claim") or ""),
                splits=False,
                why="low-confidence inference",
                source="inference",
                gain=float(inf.get("confidence") or 0),
            )
    return candidates


def rerank(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(candidates, key=lambda c: float(c.get("gain") or 0), reverse=True)


def _already_in_repo(concern: str, ledger: PlanningLedger) -> bool:
    blob = " ".join(
        [
            ledger.original_request or "",
            " ".join(str(f.get("claim") or "") for f in ledger.task_ledger.get("facts") or []),
            " ".join(str(p) for p in ledger.change_set_paths()),
        ]
    ).lower()
    c = concern.lower()
    if "framework" in c or "fastapi" in c or "express" in c:
        return any(h in blob for h in _REPO_DECIDED_HINTS) or "framework" in " ".join(
            ledger.task_ledger.get("rejected_concerns") or []
        )
    if c in {str(x).lower() for x in ledger.task_ledger.get("rejected_concerns") or []}:
        return True
    for fact in ledger.task_ledger.get("facts") or []:
        if c in str(fact.get("claim") or "").lower():
            return True
    return False


def _already_answered(concern: str, ledger: PlanningLedger) -> bool:
    c = concern.lower()
    for log in ledger.task_ledger.get("answer_log") or []:
        if c in str(log.get("question_id") or "").lower() or c in str(log.get("implies") or "").lower():
            return True
    rejected = {str(x).lower() for x in ledger.task_ledger.get("rejected_concerns") or []}
    return c in rejected


def _unanswerable_by_user(concern: str) -> bool:
    c = concern.lower()
    return any(tok in c for tok in _UNANSWERABLE)


def _low_gain(candidate: dict[str, Any]) -> bool:
    return float(candidate.get("gain") or 0) < 0.25 and not candidate.get("splits_designs")


def _redundant(concern: str, ledger: PlanningLedger, kept: list[dict[str, Any]]) -> bool:
    c = concern.lower()
    for prior in kept:
        if str(prior.get("concern") or "").lower() == c:
            return True
    for log in ledger.task_ledger.get("answer_log") or []:
        if str(log.get("question_id") or "").lower() == c:
            return True
    return False


def gate_prune(candidates: list[dict[str, Any]], ledger: PlanningLedger) -> tuple[list[dict[str, Any]], bool]:
    """Drop concerns that must not be asked. Returns (survivors, thin_evidence)."""
    thin = False
    kept: list[dict[str, Any]] = []
    seed_count = len(ledger.progress.get("seeds") or [])
    if seed_count < 2 and str(ledger.progress.get("last_deepen_reason") or "") != "exhausted":
        # Not enough evidence for grounded options on product questions.
        thin = seed_count == 0

    for cand in candidates:
        concern = str(cand.get("concern") or "")
        if _already_in_repo(concern, ledger):
            ledger.reject_concern(concern)
            continue
        if _already_answered(concern, ledger):
            continue
        if not cand.get("splits_designs") and str(cand.get("source") or "") == "inference":
            # Not blocking — either design can proceed
            continue
        if _unanswerable_by_user(concern):
            thin = True
            ledger.progress["last_deepen_reason"] = f"unanswerable_by_user:{concern}"
            continue
        if _low_gain(cand):
            continue
        if _redundant(concern, ledger, kept):
            continue
        kept.append(cand)

    ledger.task_ledger["open_decisions"] = [
        {
            "id": c.get("id"),
            "concern": c.get("concern"),
            "splits_designs": bool(c.get("splits_designs")),
            "why_blocking": c.get("why_blocking"),
        }
        for c in kept
    ]
    return kept, thin


def _designs_cite_ungrown(ledger: PlanningLedger) -> bool:
    cs = ledger.change_set_paths()
    seeds = {
        str(s.get("path") or "").replace("\\", "/")
        for s in (ledger.progress.get("seeds") or [])
        if s.get("path")
    }
    designs = ledger.task_ledger.get("competing_designs") or {}
    for key in ("A", "B"):
        for path in (designs.get(key) or {}).get("files") or []:
            n = str(path).replace("\\", "/")
            if n and n not in cs and n not in seeds:
                return True
    return False


def evaluate(
    ledger: PlanningLedger,
    *,
    auto_fact_confidence: float = 0.85,
    assemble_confidence: float = 1.0,
) -> dict[str, Any]:
    """Promote high-confidence inferences; return critic verdict. No search."""
    remaining_inf: list[dict[str, Any]] = []
    for inf in list(ledger.task_ledger.get("inferences") or []):
        conf = float(inf.get("confidence") or 0)
        paths = inf.get("evidence_paths") or []
        if conf >= auto_fact_confidence and paths:
            ledger.add_fact(
                str(inf.get("claim") or ""),
                evidence_paths=list(paths),
                source="inference",
            )
        else:
            remaining_inf.append(inf)
    ledger.task_ledger["inferences"] = remaining_inf
    ledger.task_ledger["shown_inferences"] = [
        {"claim": i.get("claim"), "confidence": i.get("confidence")} for i in remaining_inf
    ] + [
        {"claim": f.get("claim"), "confidence": 1.0}
        for f in ledger.task_ledger.get("facts") or []
        if str(f.get("source") or "") == "inference"
    ]

    scored = score_onto(ledger)
    ranked = rerank(scored)
    kept, thin = gate_prune(ranked, ledger)
    if assemble_confidence < 0.4 or len(ledger.progress.get("seeds") or []) < 2:
        if kept:
            thin = True
    if _designs_cite_ungrown(ledger) and kept:
        thin = True
        ledger.progress["last_deepen_reason"] = ledger.progress.get("last_deepen_reason") or "ungrown_design_files"
    return {
        "open_decisions": kept,
        "thin_evidence": thin,
        "ask": bool(kept) and not thin,
    }


async def evaluate_async(
    ledger: PlanningLedger,
    *,
    auto_fact_confidence: float = 0.85,
    assemble_confidence: float = 1.0,
    gateway: Any | None = None,
) -> dict[str, Any]:
    """Heuristic ScoreOnto→ReRank→GatePrune, then optional retrieval-model JSON overlay."""
    import json

    from app.planning.gateway_prompts import CRITIC_PROMPT

    verdict = evaluate(
        ledger,
        auto_fact_confidence=auto_fact_confidence,
        assemble_confidence=assemble_confidence,
    )
    if gateway is None or not hasattr(gateway, "complete_planning_json"):
        return verdict
    excerpt = {
        "design_diff": ledger.task_ledger.get("design_diff"),
        "open_decisions": ledger.task_ledger.get("open_decisions"),
        "layer_coverage": ledger.task_ledger.get("layer_coverage"),
        "rejected_concerns": ledger.task_ledger.get("rejected_concerns"),
        "facts": (ledger.task_ledger.get("facts") or [])[:12],
        "seeds": ledger.progress.get("seeds"),
    }
    try:
        data = await gateway.complete_planning_json(
            CRITIC_PROMPT.format(ledger=json.dumps(excerpt, ensure_ascii=False)[:6000]),
            max_tokens=800,
        )
    except Exception:
        return verdict
    if not isinstance(data, dict):
        return verdict
    for fact in data.get("promote_facts") or []:
        if isinstance(fact, dict) and fact.get("claim"):
            ledger.add_fact(
                str(fact["claim"]),
                evidence_paths=list(fact.get("evidence_paths") or []),
                source="inference",
            )
    for concern in data.get("drop_concerns") or []:
        ledger.reject_concern(str(concern))
    llm_decisions = data.get("open_decisions")
    if isinstance(llm_decisions, list) and llm_decisions:
        pruned, thin = gate_prune(llm_decisions, ledger)
        verdict = {
            "open_decisions": pruned,
            "thin_evidence": bool(data.get("thin_evidence")) or thin or verdict.get("thin_evidence"),
            "ask": bool(pruned) and not (bool(data.get("thin_evidence")) or thin or verdict.get("thin_evidence")),
        }
    elif data.get("thin_evidence"):
        verdict["thin_evidence"] = True
        verdict["ask"] = False
    return verdict
