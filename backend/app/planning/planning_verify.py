"""Verify/repair CHANGE SET before compose gates."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from app.planning.analog_paths import analog_score, propose_wires
from app.planning.constraints import is_generated_path
from app.planning.grounding import distinctive_tokens, extract_terms
from app.planning.ledger import PlanningLedger, change_entry, create_entry, read_entry
from app.planning.semantic_parse import get_semantic_parse


def _norm(path: str) -> str:
    return (path or "").replace("\\", "/").strip()


def _brief_stems(ledger: PlanningLedger) -> list[str]:
    brief = ledger.progress.get("planning_brief") or {}
    stems: list[str] = []
    if isinstance(brief, dict):
        for s in brief.get("must_read_stems") or []:
            if s:
                stems.append(str(s).lower())
        for c in brief.get("constraints") or []:
            for tok in distinctive_tokens(str(c)):
                if len(tok) >= 3:
                    stems.append(tok.lower())
    return list(dict.fromkeys(stems))


def repair_create_analogs(ledger: PlanningLedger, indexed: set[str]) -> bool:
    """Fill empty pattern_from on CREATE entries from indexed neighbors."""
    from app.intelligence.test_paths import is_test_file

    indexed_n = {_norm(p) for p in indexed if _norm(p)}
    request = ledger.original_request or ""
    brief = ledger.progress.get("planning_brief") or {}
    entities = brief.get("entities") if isinstance(brief, dict) else []
    must = list(entities or []) + list(ledger.progress.get("must_reuse") or [])
    profile = ledger.progress.get("repo_profile") or {}
    ui_ext = {".tsx", ".jsx", ".vue"}
    if str(profile.get("ui") or "") == "none":
        ui_ext = set()

    changed = False
    cs = ledger.task_ledger.get("change_set") or {}
    for entry in list(cs.get("create") or []):
        path = _norm(str(entry.get("path") or ""))
        analog = _norm(str(entry.get("pattern_from") or ""))
        if not path or analog:
            continue
        parent = str(Path(path).parent).replace("\\", "/")
        suffix = Path(path).suffix.lower()
        candidates = [
            p
            for p in indexed_n
            if not is_test_file(p)
            and p != path
            and str(Path(p).parent).replace("\\", "/") == parent
        ]
        if not candidates:
            candidates = [p for p in indexed_n if not is_test_file(p) and p != path]
        if suffix in ui_ext:
            ui_cands = [p for p in candidates if Path(p).suffix.lower() in ui_ext]
            if ui_cands:
                candidates = ui_cands
        if not candidates:
            ledger.add_fact(f"no_analog_for:{path}", source="verify")
            continue
        best = max(candidates, key=lambda p: (analog_score(p, request=request, must_reuse=must), -len(p)))
        entry["pattern_from"] = best
        if not str(entry.get("what_goes_here") or "").strip():
            entry["what_goes_here"] = f"Follow structure of `{Path(best).name}` in the same area."
        changed = True
    return changed


def ensure_constraint_reads(ledger: PlanningLedger, indexed: set[str]) -> bool:
    stems = _brief_stems(ledger)
    if not stems:
        return False
    indexed_n = {_norm(p) for p in indexed if _norm(p)}
    cs_paths = ledger.change_set_paths()
    changed = False
    for stem in stems:
        matched = False
        for path in sorted(indexed_n):
            pstem = Path(path).stem.lower()
            if stem in pstem or stem in path.lower():
                if path not in cs_paths:
                    if ledger.upsert_change(
                        "read",
                        read_entry(path=path, why=f"Reuse/style analog for constraint `{stem}`"),
                    ):
                        changed = True
                matched = True
                break
        if not matched:
            terms = extract_terms(ledger.original_request or "", indexed_n)
            for ident in terms.get("identifiers") or []:
                if stem in ident.lower():
                    for path in indexed_n:
                        if stem in Path(path).stem.lower() and path not in cs_paths:
                            if ledger.upsert_change(
                                "read",
                                read_entry(path=path, why=f"Constraint analog `{stem}`"),
                            ):
                                changed = True
                            break
    return changed


def ensure_integration_wires(
    ledger: PlanningLedger,
    indexed: set[str],
    *,
    repo: Any | None = None,
    project_id: str = "",
) -> bool:
    sp = get_semantic_parse(ledger)
    brief = ledger.progress.get("planning_brief") or {}
    surfaces_raw = list(sp.decision_pattern.surface_files) + list(sp.surface_targets)
    if isinstance(brief, dict):
        for p in ledger.progress.get("indexed_paths") or []:
            n = _norm(str(p))
            if not n:
                continue
            for surf in brief.get("surfaces") or []:
                if str(surf).lower() in n.lower() or str(surf).lower() in Path(n).stem.lower():
                    surfaces_raw.append(n)

    creates = list((ledger.task_ledger.get("change_set") or {}).get("create") or [])
    if not creates and not sp.decision_pattern.wire_only_surfaces:
        return False

    changed = False
    modify_paths = {
        _norm(e.get("path") or "")
        for e in (ledger.task_ledger.get("change_set") or {}).get("modify") or []
    }
    wire_paths = {
        _norm(e.get("path") or "")
        for e in (ledger.task_ledger.get("change_set") or {}).get("wire") or []
    }

    surface_paths: set[str] = set()
    for raw in surfaces_raw:
        n = _norm(str(raw))
        if n and n in indexed:
            surface_paths.add(n)

    if sp.decision_pattern.wire_only_surfaces or (creates and surface_paths):
        for path in surface_paths:
            if path in modify_paths or path in wire_paths:
                continue
            if ledger.upsert_change(
                "wire",
                change_entry(
                    path=path,
                    why="Surface target — wire shared component",
                    change="Import and render the new module",
                ),
            ):
                changed = True

    for entry in propose_wires(ledger, indexed, repo=repo, project_id=project_id):
        if ledger.upsert_change("wire", entry):
            changed = True
    return changed


def strip_generated_paths(ledger: PlanningLedger) -> bool:
    changed = False
    cs = ledger.task_ledger.setdefault("change_set", {"modify": [], "create": [], "wire": [], "read": []})
    for bucket in ("modify", "wire"):
        kept = []
        for entry in cs.get(bucket) or []:
            path = _norm(str(entry.get("path") or ""))
            if path and is_generated_path(path):
                ledger.upsert_change("read", read_entry(path=path, why="generated artifact (read-only)"))
                changed = True
                continue
            kept.append(entry)
        cs[bucket] = kept
    return changed


def run_verify(
    ledger: PlanningLedger,
    indexed: set[str],
    *,
    repo: Any | None = None,
    project_id: str = "",
) -> bool:
    """Single verify/repair pass. Returns True if anything changed."""
    changed = False
    if repair_create_analogs(ledger, indexed):
        changed = True
    if ensure_constraint_reads(ledger, indexed):
        changed = True
    if ensure_integration_wires(ledger, indexed, repo=repo, project_id=project_id):
        changed = True
    if strip_generated_paths(ledger):
        changed = True
    return changed


def verify_contract_citations(text: str, indexed: set[str]) -> list[str]:
    """Mechanical check: cited paths must exist in index."""
    import re

    indexed_n = {_norm(p) for p in indexed if _norm(p)}
    errors: list[str] = []
    for m in re.finditer(r"`([^`]+\.\w+)(?::\d+(?:-\d+)?)?`", text or ""):
        path = _norm(m.group(1))
        if path and path not in indexed_n and not is_generated_path(path):
            errors.append(f"invented cite path: {path}")
    return errors
