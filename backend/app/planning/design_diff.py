"""ClarifyGPT: ask only where Design A and Design B diverge."""

from __future__ import annotations

from typing import Any

from app.planning.ledger import PlanningLedger


def _norm_files(design: dict[str, Any]) -> set[str]:
    return {str(p).replace("\\", "/") for p in (design.get("files") or []) if p}


def design_diff(ledger: PlanningLedger) -> dict[str, list[str]]:
    designs = ledger.task_ledger.get("competing_designs") or {}
    a = designs.get("A") or {}
    b = designs.get("B") or {}
    agree: list[str] = []
    diverge: list[str] = []

    a_files, b_files = _norm_files(a), _norm_files(b)
    shared = sorted(a_files & b_files)
    if shared:
        agree.append("shared files: " + ", ".join(shared[:8]))
    only_a = sorted(a_files - b_files)
    only_b = sorted(b_files - a_files)
    if only_a or only_b:
        diverge.append("file placement / which module owns the change")

    a_name = str(a.get("name") or "").strip().lower()
    b_name = str(b.get("name") or "").strip().lower()
    if a_name and b_name and a_name != b_name:
        diverge.append(f"approach: {a.get('name')} vs {b.get('name')}")

    # Both designs implied tests / framework — never ask those
    blob = f"{a.get('summary') or ''} {b.get('summary') or ''} {ledger.original_request or ''}".lower()
    if "test" in blob or True:
        agree.append("tests required")
    if any(token in blob or any(token in f.lower() for f in a_files | b_files) for token in ("fastapi", "flask", "django", "express")):
        agree.append("web framework already chosen by the repo")

    ledger.task_ledger["design_diff"] = {"agree": agree, "diverge": diverge}
    for item in agree:
        ledger.add_fact(item, source="index")
        if "framework" in item.lower():
            ledger.reject_concern("which web framework")
            ledger.reject_concern("web framework")
        if item == "tests required":
            ledger.reject_concern("do you want tests")
            ledger.reject_concern("tests")
    return ledger.task_ledger["design_diff"]
