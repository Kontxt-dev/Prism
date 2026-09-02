"""Completeness gates — the real stop condition (not turn caps)."""

from __future__ import annotations

from typing import Any

from app.intelligence.test_paths import is_test_file
from app.planning.ledger import LAYER_KEYS, PlanningLedger


def _norm(path: str) -> str:
    return (path or "").replace("\\", "/").strip()


def layer_auditor_complete(ledger: PlanningLedger) -> tuple[bool, list[str]]:
    """Informational: coverage rows should have a state and reason. Never blocks compose."""
    missing: list[str] = []
    coverage = ledger.task_ledger.get("layer_coverage") or {}
    for key in LAYER_KEYS:
        row = coverage.get(key) or {}
        state = str(row.get("state") or "")
        reason = str(row.get("reason") or "").strip()
        if state and state not in {"covered", "not_applicable", "missing"}:
            missing.append(f"layer:{key} state={state}")
        elif state in {"covered", "not_applicable"} and not reason:
            missing.append(f"layer:{key} missing reason")
    return (not missing, missing)


def grounding_complete(ledger: PlanningLedger, indexed_files: set[str]) -> tuple[bool, list[str]]:
    """Compose gate: grounded names in CHANGE SET, paths valid, no invented files."""
    errors: list[str] = []
    indexed = {_norm(p) for p in indexed_files if p}
    cs_paths = ledger.change_set_paths()
    pending_paths: set[str] = set()
    from app.planning.question_compiler import option_implies_paths

    for q in ledger.pending_questions():
        for opt in q.get("options") or []:
            pending_paths |= set(option_implies_paths(opt, indexed=indexed))
    for path in ledger.progress.get("request_tier0") or ledger.progress.get("grounded_tier0") or []:
        n = _norm(str(path))
        if not n or n not in indexed:
            continue
        if n not in cs_paths and n not in pending_paths:
            errors.append(f"grounded path not in CHANGE SET: {n}")
    ok_paths, path_fail = change_set_paths_valid(ledger, indexed_files)
    if not ok_paths:
        if coerce_existing_creates(ledger, indexed_files):
            ok_paths, path_fail = change_set_paths_valid(ledger, indexed_files)
        if not ok_paths:
            errors.extend(path_fail)
    return (not errors, errors)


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
        if analog and (is_test_file(path) or "test" in str(entry.get("purpose") or "").lower()):
            if analog not in indexed or not is_test_file(analog):
                errors.append(f"create test analog is not an indexed test file: {analog or path}")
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


def no_generated_paths(ledger: PlanningLedger) -> tuple[bool, list[str]]:
    """Gate: MODIFY/WIRE must not target generated artifacts."""
    from app.planning.constraints import is_generated_path

    errors: list[str] = []
    cs = ledger.task_ledger.get("change_set") or {}
    for bucket in ("modify", "wire"):
        for entry in cs.get(bucket) or []:
            path = _norm(str(entry.get("path") or ""))
            if path and is_generated_path(path):
                errors.append(f"generated path in {bucket}: {path}")
    return (not errors, errors)


def integration_wire_required(ledger: PlanningLedger, indexed_files: set[str]) -> tuple[bool, list[str]]:
    """Gate: centralized create / wire-only surfaces need WIRE entries."""
    from app.planning.semantic_parse import get_semantic_parse

    indexed = {_norm(p) for p in indexed_files if p}
    cs = ledger.task_ledger.get("change_set") or {}
    creates = list(cs.get("create") or [])
    wire_paths = {_norm(str(e.get("path") or "")) for e in (cs.get("wire") or []) if e.get("path")}
    modify_paths = {_norm(str(e.get("path") or "")) for e in (cs.get("modify") or []) if e.get("path")}
    sp = get_semantic_parse(ledger)
    pattern = sp.decision_pattern
    if not creates and not pattern.wire_only_surfaces:
        return True, []

    surfaces: set[str] = set()
    for raw in list(pattern.surface_files) + list(sp.surface_targets):
        n = _norm(str(raw))
        if n and n in indexed:
            surfaces.add(n)
    brief = ledger.progress.get("planning_brief") or {}
    if isinstance(brief, dict):
        for p in ledger.progress.get("indexed_paths") or []:
            n = _norm(str(p))
            if not n:
                continue
            for surf in brief.get("surfaces") or []:
                if str(surf).lower() in n.lower():
                    surfaces.add(n)

    errors: list[str] = []
    if pattern.wire_only_surfaces or creates:
        for path in surfaces:
            if path not in wire_paths and path not in modify_paths:
                errors.append(f"integration wire missing for surface: {path}")
    return (not errors, errors)


def constraint_read_required(ledger: PlanningLedger, indexed_files: set[str]) -> tuple[bool, list[str]]:
    """Gate: reuse/style constraints from brief must have READ analogs."""
    from pathlib import Path

    from app.planning.planning_verify import _brief_stems

    stems = _brief_stems(ledger)
    if not stems:
        return True, []
    indexed = {_norm(p) for p in indexed_files if p}
    read_paths = {_norm(str(e.get("path") or "")) for e in (ledger.task_ledger.get("change_set") or {}).get("read") or []}
    errors: list[str] = []
    for stem in stems:
        matched = any(
            stem in Path(p).stem.lower() or stem in p.lower()
            for p in read_paths
        )
        if not matched:
            has_index = any(stem in Path(p).stem.lower() or stem in p.lower() for p in indexed)
            if has_index:
                errors.append(f"constraint read missing for stem: {stem}")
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
    ok_layers, layer_fail = grounding_complete(ledger, indexed_files)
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
    ok_gen, gen_fail = no_generated_paths(ledger)
    if not ok_gen:
        failures.extend(gen_fail)
    ok_wire, wire_fail = integration_wire_required(ledger, indexed_files)
    if not ok_wire:
        failures.extend(wire_fail)
    ok_read, read_fail = constraint_read_required(ledger, indexed_files)
    if not ok_read:
        failures.extend(read_fail)
    if require_prompt_critic and not ledger.task_ledger.get("prompt_critic_passed"):
        failures.append("prompt_critic not passed")
    return (not failures, failures)


def can_compose(ledger: PlanningLedger, indexed_files: set[str], *, min_confidence: float = 0.85) -> bool:
    ok, _ = evaluate_pre_compose_gates(ledger, indexed_files=indexed_files, min_confidence=min_confidence)
    return ok
