"""Change-plan path grounding against index / pack evidence."""

from __future__ import annotations

import re
from typing import Any

from app.schemas.execution_spec import ExecutionSpec

_DO_NOT_TOUCH_PATTERNS = (
    re.compile(r"(^|/)(node_modules|dist|build|\.git|__pycache__|\.venv|venv)(/|$)", re.I),
    re.compile(r"(package-lock\.json|yarn\.lock|pnpm-lock\.yaml|poetry\.lock|Cargo\.lock)$", re.I),
    re.compile(r"\.(min\.(js|css)|map)$", re.I),
    re.compile(r"(^|/)(migrations?)/\d+", re.I),
)


def _known_paths(pack: dict[str, Any] | None, indexed_paths: set[str] | None) -> set[str]:
    known: set[str] = set()
    if indexed_paths:
        known |= {p.replace("\\", "/") for p in indexed_paths}
    if not pack:
        return known
    for section in ("primary_evidence", "related_evidence", "definitions", "repository_map"):
        for item in pack.get(section) or []:
            if isinstance(item, dict):
                fp = item.get("file_path") or item.get("path")
                if fp:
                    known.add(str(fp).replace("\\", "/"))
            elif isinstance(item, str):
                known.add(item.replace("\\", "/"))
    return known


def _norm(p: str) -> str:
    return p.replace("\\", "/").lstrip("./").lstrip("?")


def default_do_not_touch(indexed_paths: set[str] | None = None) -> list[str]:
    """Heuristic protected paths (lockfiles / generated) — sample from index when available."""
    base = [
        "package-lock.json",
        "yarn.lock",
        "pnpm-lock.yaml",
        "poetry.lock",
        "Cargo.lock",
    ]
    if not indexed_paths:
        return base
    found: list[str] = []
    for p in sorted(indexed_paths):
        n = _norm(p)
        if any(rx.search(n) for rx in _DO_NOT_TOUCH_PATTERNS):
            found.append(n)
        if len(found) >= 8:
            break
    return found or base


def path_in_index(path: str, known: set[str]) -> bool:
    n = _norm(path)
    if n in known:
        return True
    return any(k.endswith(n) or n.endswith(k) for k in known)


def ground_change_plan(
    spec: ExecutionSpec,
    *,
    pack: dict[str, Any] | None = None,
    indexed_paths: set[str] | None = None,
) -> tuple[ExecutionSpec, list[str]]:
    """
    Reject invented MODIFY paths that do not exist unless marked CREATE.
    CREATE may be new paths; if CREATE path already exists, demote to MODIFY.
    Returns (grounded_spec, warnings).
    """
    known = _known_paths(pack, indexed_paths)
    warnings: list[str] = []
    create_set = {_norm(p) for p in spec.create}

    grounded_modify: list[str] = []
    for path in spec.modify:
        n = _norm(path)
        if not known:
            grounded_modify.append(path)
            warnings.append("Grounding without full index — MODIFY kept unverified")
            continue
        if path_in_index(path, known):
            grounded_modify.append(path)
        elif n in create_set:
            warnings.append(f"MODIFY path also in CREATE (kept as create): {path}")
        else:
            warnings.append(f"Rejected invented MODIFY path (not in index/pack): {path}")

    grounded_create: list[str] = []
    for path in spec.create:
        n = _norm(path)
        if known and path_in_index(path, known):
            warnings.append(f"CREATE path already exists — moved to MODIFY: {path}")
            if path not in grounded_modify:
                grounded_modify.append(path)
            continue
        grounded_create.append(path)

    do_not = list(spec.do_not_touch)
    if not do_not:
        do_not = default_do_not_touch(indexed_paths)

    grounded_modify = grounded_modify[: max(spec.max_files, 24) if spec.max_files else 24]
    grounded_create = grounded_create[: max(spec.max_new_files, 3) if spec.max_new_files else 3]

    return (
        spec.model_copy(
            update={
                "modify": grounded_modify,
                "create": grounded_create,
                "do_not_touch": do_not[:12],
                "read_anchors": list(spec.read_anchors)[:12],
                "approach": list(spec.approach),
            }
        ),
        warnings,
    )
