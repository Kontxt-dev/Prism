"""Axis helpers for question validation and prompt critic (legacy ScoreOnto removed)."""

from __future__ import annotations

from app.planning.ledger import PlanningLedger

CANONICAL_AXES = (
    "state_owner",
    "display_surface",
    "extend_vs_create",
    "blast_radius",
    "persist",
)

_UNANSWERABLE = (
    "symbol",
    "function name",
    "class name",
    "line number",
    "internal identifier",
)


def canonicalize_axis(concern: str, *, explicit: str | None = None) -> str:
    """Map free-text concerns onto a stable axis id so wording drift cannot reopen a decision."""
    if explicit and str(explicit).strip() in CANONICAL_AXES:
        return str(explicit).strip()
    c = (concern or "").strip().lower()
    if c.startswith("approach:") or " vs " in c:
        if any(tok in c for tok in ("nav", "sidebar", "toast", "display", "shown", "ui")):
            return "display_surface"
        if any(tok in c for tok in ("store", "state")):
            return "state_owner"
        if any(tok in c for tok in ("extend vs create", "extend_vs_create", "create new file")):
            return "extend_vs_create"
        return "blast_radius"
    if any(
        tok in c
        for tok in (
            "notify",
            "notification",
            "display",
            "sidebar",
            "toast",
            "where should",
            "shown",
            "ui placement",
        )
    ):
        return "display_surface"
    if any(tok in c for tok in ("extend vs", "create new", "new file", "extend existing")):
        return "extend_vs_create"
    if any(tok in c for tok in ("redux", "state_owner", "store", "state owner")):
        return "state_owner"
    if any(
        tok in c
        for tok in (
            "persist",
            "database",
            "localstorage",
            "backend api",
            "model placement",
            "service placement",
            "persistence",
        )
    ):
        return "persist"
    if any(
        tok in c
        for tok in (
            "blast",
            "how many",
            "file placement",
            "which module",
            "retry layer",
            "fanout",
            "individually",
        )
    ):
        return "blast_radius"
    if "placement" in c:
        if any(tok in c for tok in ("model", "service", "persistence", "api")):
            return "persist"
        if any(tok in c for tok in ("ui", "types")):
            return "display_surface"
        return "blast_radius"
    return "blast_radius"


def closed_axes(ledger: PlanningLedger) -> set[str]:
    out: set[str] = set()
    for log in ledger.task_ledger.get("answer_log") or []:
        if str(log.get("option_id") or "") == "regenerate":
            continue
        axis = str(log.get("axis") or "").strip()
        if axis in CANONICAL_AXES:
            out.add(axis)
            continue
        qid = str(log.get("question_id") or "")
        if qid:
            out.add(canonicalize_axis(qid))
    return out


def unanswerable_by_user(concern: str) -> bool:
    c = concern.lower()
    return any(tok in c for tok in _UNANSWERABLE)
