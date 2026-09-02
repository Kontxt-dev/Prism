"""Completeness gates — the real stop condition (not turn caps)."""

from __future__ import annotations

from typing import Any

from app.planning.ledger import LAYER_KEYS, PlanningLedger


def _norm(path: str) -> str:
    return (path or "").replace("\\", "/").strip()


def layer_auditor_complete(ledger: PlanningLedger) -> tuple[bool, list[str]]:
    missing: list[str] = []
    coverage = ledger.task_ledger.get("layer_coverage") or {}
    for key in LAYER_KEYS:
        row = coverage.get(key) or {}
        state = str(row.get("state") or "")
        reason = str(row.get("reason") or "").strip()
        if state not in {"covered", "not_applicable"}:
            missing.append(f"layer:{key} state={state or 'unset'}")
        elif not reason:
            missing.append(f"layer:{key} missing reason")
    return (not missing, missing)


def coerce_existing_creates(ledger: PlanningLedger, indexed_files: set[str]) -> bool:
    """Gate 4: CREATE path that already exists must become MODIFY."""
    from app.planning.ledger import change_entry

    indexed = {_norm(p) for p in indexed_files if p}
    cs = ledger.task_ledger.setdefault("change_set", {"modify": [], "create": [], "wire": [], "read": []})
    remaining: list[dict[str, Any]] = []
    grew = False
    for entry in list(cs.get("create") or []):
        path = _norm(str(entry.get("path") or ""))
        if path and path in indexed:
            ledger.upsert_change(
                "modify",
                change_entry(
                    path=path,
                    why=str(entry.get("purpose") or "Path already exists in the index"),
                    change=str(entry.get("what_goes_here") or entry.get("purpose") or "Modify the existing file"),
                ),
            )
            grew = True
        else:
            remaining.append(entry)
    cs["create"] = remaining
    return grew


def change_set_paths_valid(
    ledger: PlanningLedger, indexed_files: set[str]
) -> tuple[bool, list[str]]:
    indexed = {_norm(p) for p in indexed_files if p}
    errors: list[str] = []
    cs = ledger.task_ledger.get("change_set") or {}
    for bucket in ("modify", "wire", "read"):
        for entry in cs.get(bucket) or []:
            path = _norm(str(entry.get("path") or ""))
            if not path:
                errors.append(f"{bucket}: empty path")
            elif path not in indexed:
                errors.append(f"{bucket} path not in index: {path}")
    for entry in cs.get("create") or []:
        path = _norm(str(entry.get("path") or ""))
        if not path:
            errors.append("create: empty path")
        elif path in indexed:
            errors.append(f"create path already exists (should be MODIFY): {path}")
        analog = _norm(str(entry.get("pattern_from") or ""))
        no_analog = path in ledger.no_analog_facts()
        if not analog and not no_analog:
            errors.append(f"create missing pattern_from: {path}")
        elif analog and analog not in indexed and not no_analog:
            errors.append(f"create analog not in index: {analog}")
    return (not errors, errors)


def open_decisions_empty(ledger: PlanningLedger) -> bool:
    return not list(ledger.task_ledger.get("open_decisions") or [])


def change_set_fixed_point(ledger: PlanningLedger) -> bool:
    return bool(ledger.task_ledger.get("change_set_fixed_point"))


def auto_promoted_inferences_grounded(
    ledger: PlanningLedger, *, min_confidence: float
) -> tuple[bool, list[str]]:
    """Gate 7: auto-promoted facts must have evidence paths."""
    errors: list[str] = []
    for fact in ledger.task_ledger.get("facts") or []:
        if str(fact.get("source") or "") != "inference":
            continue
        paths = fact.get("evidence_paths") or []
        if not paths:
            errors.append(f"inferred fact lacks evidence: {fact.get('claim')}")
    # Remaining inferences below threshold are chips, not blockers.
    _ = min_confidence
    return (not errors, errors)


def evaluate_pre_compose_gates(
    ledger: PlanningLedger,
    *,
    indexed_files: set[str],
    min_confidence: float = 0.85,
    require_prompt_critic: bool = False,
) -> tuple[bool, list[str]]:
    """Gates 1–5 and 7. Prompt critic (gate 6) is applied after compose."""
    failures: list[str] = []
    if not open_decisions_empty(ledger):
        ids = [str(d.get("id") or d.get("concern") or "?") for d in ledger.task_ledger.get("open_decisions") or []]
        failures.append("open_decisions: " + ", ".join(ids))
    if not change_set_fixed_point(ledger):
        failures.append("change_set not at fixed-point")
    ok_layers, layer_fail = layer_auditor_complete(ledger)
    if not ok_layers:
        failures.extend(layer_fail)
    ok_paths, path_fail = change_set_paths_valid(ledger, indexed_files)
    if not ok_paths:
        # Retry after coercing CREATE→MODIFY in case the caller has not yet.
        if coerce_existing_creates(ledger, indexed_files):
            ok_paths, path_fail = change_set_paths_valid(ledger, indexed_files)
        if not ok_paths:
            failures.extend(path_fail)
    ok_inf, inf_fail = auto_promoted_inferences_grounded(ledger, min_confidence=min_confidence)
    if not ok_inf:
        failures.extend(inf_fail)
    if require_prompt_critic and not ledger.task_ledger.get("prompt_critic_passed"):
        failures.append("prompt_critic not passed")
    return (not failures, failures)


def can_compose(ledger: PlanningLedger, indexed_files: set[str], *, min_confidence: float = 0.85) -> bool:
    ok, _ = evaluate_pre_compose_gates(ledger, indexed_files=indexed_files, min_confidence=min_confidence)
    return ok
