"""Single CHANGE SET normalization pass — index enforcement + semantic_parse rules."""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from typing import Any

from app.planning.constraints import is_generated_path, parse_constraints, promotion_tier0_paths, winner_paths
from app.planning.ledger import PlanningLedger, change_entry, read_entry
from app.planning.semantic_parse import get_semantic_parse


def _norm(path: str) -> str:
    return (path or "").replace("\\", "/").strip()


def _modify_paths(ledger: PlanningLedger) -> set[str]:
    cs = ledger.task_ledger.get("change_set") or {}
    return {_norm(str(e.get("path") or "")) for e in (cs.get("modify") or []) if e.get("path")}


def _fanout_violations(ledger: PlanningLedger, modify: set[str]) -> set[str]:
    cons = parse_constraints(ledger)
    if not cons.no_per_file_fanout:
        cap = cons.max_sibling_modifies
        if cap is None:
            sp = get_semantic_parse(ledger)
            if sp.decision_pattern.kind == "centralized_create":
                cap = 1
            else:
                return set()
        else:
            cap = int(cap)
    else:
        cap = int(cons.max_sibling_modifies or 1)
    by_dir: dict[str, list[str]] = defaultdict(list)
    for path in modify:
        by_dir[str(Path(path).parent).replace("\\", "/")].append(path)
    violations: set[str] = set()
    promote = promotion_tier0_paths(ledger)
    winner = winner_paths(ledger)
    for _directory, paths in by_dir.items():
        if len(paths) <= cap:
            continue
        protected = {p for p in paths if p in promote or p in winner}
        for p in paths:
            if p not in protected:
                violations.add(p)
    return violations


def _denylist_prefix(path: str) -> bool:
    n = _norm(path).lower()
    for prefix in (".vscode/", ".idea/", "node_modules/", ".next/", "dist/"):
        if n.startswith(prefix) or f"/{prefix}" in n:
            return True
    return False


def normalize_change_set(
    ledger: PlanningLedger,
    indexed: set[str],
    *,
    repo: Any | None = None,
    project_id: str = "",
) -> bool:
    """Validate and repair CHANGE SET. Returns True if anything changed."""
    indexed_n = {_norm(p) for p in indexed if _norm(p)}
    promote = promotion_tier0_paths(ledger)
    winner = winner_paths(ledger)
    sp = get_semantic_parse(ledger)
    exclude = sp.exclude_paths
    wire_only = sp.decision_pattern.wire_only_surfaces
    surface = {_norm(p) for p in sp.decision_pattern.surface_files}

    cs = ledger.task_ledger.setdefault("change_set", {"modify": [], "create": [], "wire": [], "read": []})
    changed = False
    demotions: list[str] = []

    modify = list(cs.get("modify") or [])
    kept_modify: list[dict[str, Any]] = []
    for entry in modify:
        path = _norm(str(entry.get("path") or ""))
        if not path:
            continue
        if indexed_n and path not in indexed_n:
            demotions.append(path)
            continue
        if path in exclude or _denylist_prefix(path):
            ledger.upsert_change("read", read_entry(path=path, why="excluded by semantic parse"))
            demotions.append(path)
            changed = True
            continue
        if is_generated_path(path):
            ledger.upsert_change("read", read_entry(path=path, why="generated artifact (read-only)"))
            demotions.append(path)
            changed = True
            continue
        if wire_only and path in surface:
            ledger.upsert_change(
                "wire",
                change_entry(path=path, why="Surface target — wire shared component only", change="Import and render"),
            )
            demotions.append(path)
            changed = True
            continue
        if ledger.has_winning_design() and path not in winner and path not in promote:
            ledger.upsert_change("read", read_entry(path=path, why="not in winning design"))
            demotions.append(path)
            changed = True
            continue
        kept_modify.append(entry)
    cs["modify"] = kept_modify

    violations = _fanout_violations(ledger, _modify_paths(ledger))
    if violations:
        for path in violations:
            if ledger.upsert_change("read", read_entry(path=path, why="fanout constraint")):
                changed = True
            demotions.append(path)
        cs["modify"] = [e for e in cs.get("modify") or [] if _norm(str(e.get("path") or "")) not in violations]

    create_paths = {_norm(str(e.get("path") or "")) for e in (cs.get("create") or []) if e.get("path")}
    if not create_paths:
        kept_wire: list[dict[str, Any]] = []
        modify_after = _modify_paths(ledger)
        for entry in list(cs.get("wire") or []):
            path = _norm(str(entry.get("path") or ""))
            why = str(entry.get("why") or "").lower()
            if "registration" in why and path and path not in modify_after and path not in winner:
                demotions.append(path)
                changed = True
                continue
            kept_wire.append(entry)
        cs["wire"] = kept_wire

    if demotions:
        ledger.progress["repair_demotions"] = list(dict.fromkeys(demotions))
    if changed:
        from app.planning.file_cards import enrich_file_cards

        enrich_file_cards(ledger, repo=repo, project_id=project_id)
    return changed
