"""Unbounded CHANGE SET closure: graph walk + silent dependents + layer auditor.

No hop cap and no pack_budget. Hub symbols (logger/settings) are not expanded
so a shared utility does not pull in the whole repository.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from app.intelligence.artifact_cache import get_graph_adjacency, set_graph_adjacency
from app.intelligence.dependency_aware import _DEP_EDGE_TYPES
from app.intelligence.test_paths import guess_mirror_test_paths, is_test_file
from app.planning.analog_paths import indexed_path_set, no_analog_concern, propose_creates, propose_layer_modifies, propose_wires
from app.planning.completeness import coerce_existing_creates
from app.planning.ledger import (
    LAYER_KEYS,
    PlanningLedger,
    change_entry,
    read_entry,
)

_OUT_OF_SCOPE_MARKERS = (
    "/demo/",
    "/demos/",
    "/landing/",
    "/marketing/",
    "/website/",
    "/howitworks",
    "/apps/admin",
    "/samples/",
    "/example/",
    "/examples/",
)

_HUB_NAMES = {
    "get_logger",
    "logger",
    "get_settings",
    "settings",
    "logging",
    "cn",
    "clsx",
}


def _norm(path: str) -> str:
    return (path or "").replace("\\", "/").strip()


def classify_scope(path: str) -> tuple[str, str]:
    """Return (in_scope|out_of_scope, reason)."""
    p = "/" + _norm(path).lower()
    if not p.endswith("/"):
        p = p + "/"
    for marker in _OUT_OF_SCOPE_MARKERS:
        if marker.strip("/") in _norm(path).lower() or marker in p:
            return "out_of_scope", f"demo/unrelated package ({marker.strip('/')})"
    return "in_scope", ""


def is_hub_symbol(name: str) -> bool:
    n = (name or "").split(".")[-1].strip()
    return n in _HUB_NAMES or n.endswith("Logger")


def build_adjacency(edges: list[dict[str, Any]]) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    fwd: dict[str, list[str]] = {}
    rev: dict[str, list[str]] = {}
    for edge in edges:
        et = str(edge.get("edge_type") or "").lower()
        if et not in _DEP_EDGE_TYPES:
            continue
        src = str(edge.get("from_symbol_id") or "")
        dst = str(edge.get("to_symbol_id") or "")
        if not src or not dst:
            continue
        fwd.setdefault(src, []).append(dst)
        rev.setdefault(dst, []).append(src)
    return fwd, rev


def load_adjacency(repo: Any, project_id: str) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """Cache fwd/rev once per project + index generation. Never list_active_edges per hop."""
    generation: int | str = 0
    if repo is not None and hasattr(repo, "get_last_index_generation"):
        try:
            generation = int(repo.get_last_index_generation(project_id) or 0)
        except Exception:
            generation = 0
    cached = get_graph_adjacency(project_id, generation)
    if isinstance(cached, tuple) and len(cached) == 2 and isinstance(cached[0], dict):
        return cached[0], cached[1]
    edges = []
    if repo is not None and hasattr(repo, "list_active_edges"):
        try:
            edges = repo.list_active_edges(project_id) or []
        except Exception:
            edges = []
    adj = build_adjacency(edges)
    set_graph_adjacency(project_id, generation, adj)
    return adj


def _symbol_path(repo: Any, project_id: str, sid: str) -> tuple[str, str]:
    row = None
    if hasattr(repo, "get_symbol"):
        row = repo.get_symbol(project_id, sid)
    if not row:
        return "", sid
    path = _norm(str(row.get("file_path") or row.get("path") or ""))
    name = str(row.get("name") or row.get("qualified_name") or sid)
    return path, name


def walk_unbounded(
    *,
    project_id: str,
    seed_symbol_ids: list[str],
    edges: list[dict[str, Any]] | None = None,
    repo: Any,
    classify: Callable[[str], tuple[str, str]] = classify_scope,
    fwd: dict[str, list[str]] | None = None,
    rev: dict[str, list[str]] | None = None,
) -> tuple[set[str], dict[str, str], dict[str, list[str]]]:
    """BFS with no hop cap. Returns (in_scope_paths, out_of_scope{path:reason}, path->symbols)."""
    if fwd is None or rev is None:
        fwd, rev = build_adjacency(edges or [])
    visited: set[str] = set()
    in_scope: set[str] = set()
    out_of_scope: dict[str, str] = {}
    path_symbols: dict[str, list[str]] = {}
    frontier = [s for s in seed_symbol_ids if s]
    for sid in frontier:
        visited.add(sid)

    while frontier:
        nxt: list[str] = []
        for sid in frontier:
            path, name = _symbol_path(repo, project_id, sid)
            if not path:
                neighbors = fwd.get(sid, []) + rev.get(sid, [])
                for nb in neighbors:
                    if nb not in visited:
                        visited.add(nb)
                        nxt.append(nb)
                continue
            scope, reason = classify(path)
            if scope == "out_of_scope":
                out_of_scope[path] = reason
                continue
            in_scope.add(path)
            path_symbols.setdefault(path, [])
            if name not in path_symbols[path]:
                path_symbols[path].append(name)
            if is_hub_symbol(name):
                continue
            for nb in fwd.get(sid, []) + rev.get(sid, []):
                if nb in visited:
                    continue
                visited.add(nb)
                nxt.append(nb)
        frontier = nxt
    return in_scope, out_of_scope, path_symbols


def silent_dependents(
    *,
    project_id: str,
    modify_paths: set[str],
    indexed: set[str],
    repo: Any,
    request: str = "",
) -> set[str]:
    extra: set[str] = set()
    for path in list(modify_paths):
        tests: list[dict[str, Any]] = []
        if hasattr(repo, "list_test_symbols_for_file"):
            try:
                tests = repo.list_test_symbols_for_file(project_id, path) or []
            except Exception:
                tests = []
        for row in tests:
            tp = _norm(str(row.get("file_path") or ""))
            if tp in indexed:
                extra.add(tp)
        for guess in guess_mirror_test_paths(path):
            g = _norm(guess)
            if g in indexed:
                extra.add(g)
    blob = (request or "").lower()
    wants_config = any(
        k in blob for k in ("config", "setting", "env", "retry", "timeout", "flag", "notification")
    )
    if wants_config and modify_paths:
        for cfg in (
            "backend/app/config.py",
            "backend/.env.example",
            ".env.example",
            "app/config.py",
        ):
            if cfg in indexed:
                extra.add(cfg)
        for path in indexed:
            n = _norm(path).lower()
            if n.endswith("conftest.py") or n.endswith("factories.py"):
                extra.add(path)
            if wants_config and ("openapi" in n or n.endswith("swagger.json") or "feature_flag" in n):
                extra.add(path)
    extra |= _silent_index_hits(
        project_id=project_id,
        request=request,
        indexed=indexed,
        repo=repo,
    )
    return extra


def _silent_index_hits(
    *,
    project_id: str,
    request: str,
    indexed: set[str],
    repo: Any,
) -> set[str]:
    """Lexical/exact hits for config, flags, hooks, factories. Not a second assemble()."""
    extra: set[str] = set()
    blob = (request or "").strip()
    if not blob or repo is None:
        return extra
    tokens = [t for t in re.findall(r"[A-Za-z][A-Za-z0-9_]+", blob) if len(t) > 2][:8]
    if not tokens:
        return extra
    rows: list[dict[str, Any]] = []
    if hasattr(repo, "search_exact_identifiers"):
        try:
            rows.extend(repo.search_exact_identifiers(project_id, tokens, limit=12) or [])
        except Exception:
            pass
    if hasattr(repo, "search_fts"):
        try:
            rows.extend(repo.search_fts(project_id, " ".join(tokens[:4]), limit=12) or [])
        except Exception:
            pass
    hints = (
        "config",
        ".env",
        "openapi",
        "swagger",
        "feature_flag",
        "settings",
        "factory",
        "conftest",
        "/hooks/",
        "alembic",
        "migration",
    )
    for row in rows:
        path = _norm(str(row.get("file_path") or row.get("path") or ""))
        if path in indexed and any(h in path.lower() for h in hints):
            extra.add(path)
    return extra


def _layer_for_path(path: str) -> str | None:
    p = _norm(path).lower()
    if is_test_file(p):
        return "tests"
    if "/db/models" in p or "/models/" in p or p.endswith("/models.py"):
        return "model"
    if "/repositories/" in p or "/repository" in p:
        return "persistence"
    if "/services/" in p:
        return "service"
    if "/api/routes" in p or "/routes/" in p or "/routers/" in p:
        return "api"
    if "worker" in p or "queue" in p or "/celery" in p:
        return "worker"
    if p.endswith("config.py") or p.endswith(".env.example") or p.endswith("settings.py"):
        return "config"
    if "/schemas/" in p or "/types/" in p or p.endswith("types.ts"):
        return "types"
    if "/frontend/" in p or "/components/" in p:
        return "ui"
    if p.endswith("main.py") or p.endswith("__init__.py"):
        return "wiring"
    if p.endswith("readme.md") or p.endswith("agents.md") or p.endswith("claude.md"):
        return "docs"
    return None


def _path_is_hub_only(path: str, path_symbols: dict[str, list[str]]) -> bool:
    names = path_symbols.get(path) or []
    return bool(names) and all(is_hub_symbol(n) for n in names)


def audit_layers(
    ledger: PlanningLedger,
    *,
    indexed: set[str],
    seed_paths: list[str],
) -> None:
    """Mark every layer covered / missing / not_applicable with a reason."""
    cs = ledger.task_ledger.get("change_set") or {}
    all_paths = set()
    for bucket in ("modify", "create", "wire", "read"):
        for e in cs.get(bucket) or []:
            all_paths.add(_norm(str(e.get("path") or "")))
    all_paths |= {_norm(p) for p in seed_paths}

    present: dict[str, list[str]] = {k: [] for k in LAYER_KEYS}
    for path in all_paths:
        layer = _layer_for_path(path)
        if layer:
            present[layer].append(path)

    request = (ledger.original_request or "").lower()
    seed_blob = " ".join(seed_paths).lower()
    wants_ui = any(k in request or k in seed_blob for k in ("ui", "frontend", "in-app", "notification", "page"))
    wants_worker = any(k in request or k in seed_blob for k in ("queue", "worker", "enrich", "job", "retry"))
    wants_docs = "readme" in request or "document" in request

    coverage: dict[str, dict[str, str]] = {}
    for key in LAYER_KEYS:
        paths = present.get(key) or []
        if paths:
            coverage[key] = {"state": "covered", "reason": f"paths: {', '.join(sorted(paths)[:4])}"}
            continue
        applicable = True
        if key == "ui" and not wants_ui and not any("/frontend/" in p for p in indexed):
            applicable = False
        if key == "worker" and not wants_worker:
            applicable = False
        if key == "docs" and not wants_docs:
            applicable = False
        if key == "types" and not any("/schemas/" in p or "/types/" in p for p in indexed):
            # types still applicable if frontend+backend both exist
            applicable = any("/frontend/" in p for p in indexed) and any(p.endswith(".py") for p in all_paths)
        if not applicable:
            coverage[key] = {"state": "not_applicable", "reason": f"{key} not required for this change"}
        else:
            coverage[key] = {"state": "missing", "reason": f"no {key} file in CHANGE SET"}
    ledger.task_ledger["layer_coverage"] = coverage


def expand(
    ledger: PlanningLedger,
    *,
    project_id: str,
    repo: Any,
    seed_hits: list[dict[str, Any]],
    indexed_files: set[str] | None = None,
) -> bool:
    """Fixed-point expansion. Returns True if CHANGE SET grew."""
    indexed = indexed_files or indexed_path_set(repo.list_files(project_id) if hasattr(repo, "list_files") else [])
    grew = False
    seed_ids = [str(h.get("symbol_id") or "") for h in seed_hits if h.get("symbol_id")]
    seed_paths = [_norm(str(h.get("file_path") or h.get("path") or "")) for h in seed_hits]
    seed_paths = [p for p in seed_paths if p]
    fwd, rev = load_adjacency(repo, project_id)

    in_scope, out_of_scope, path_symbols = walk_unbounded(
        project_id=project_id,
        seed_symbol_ids=seed_ids,
        repo=repo,
        fwd=fwd,
        rev=rev,
    )
    ledger.progress["graph_frontier"] = sorted(in_scope)
    ledger.progress["out_of_scope"] = dict(out_of_scope)
    seed_set = set(seed_paths)
    seed_evidence: dict[str, str] = {}
    for h in seed_hits:
        p = _norm(str(h.get("file_path") or h.get("path") or ""))
        if not p:
            continue
        start = h.get("start_line") or 1
        end = h.get("end_line") or start
        seed_evidence[p] = f"{p}:{start}-{end}"

    for path in seed_paths:
        scope, reason = classify_scope(path)
        if scope == "out_of_scope":
            continue
        if ledger.upsert_change(
            "modify",
            change_entry(
                path=path,
                symbols=path_symbols.get(path) or [],
                why="Seed implementation location from retrieval",
                change="Adapt this file to the requested feature",
                evidence=seed_evidence.get(path) or path,
            ),
        ):
            grew = True

    for path in sorted(in_scope):
        if path in seed_set:
            continue
        if _path_is_hub_only(path, path_symbols):
            continue
        scope, reason = classify_scope(path)
        if scope == "out_of_scope":
            continue
        bucket = "modify"
        why = "Graph dependent of a seed symbol (unbounded closure)"
        if ledger.upsert_change(
            bucket,
            change_entry(
                path=path,
                symbols=path_symbols.get(path) or [],
                why=why,
                change="Update for signature/behavior changes from the seed",
                evidence=path,
            ),
        ):
            grew = True

    for sid in seed_ids:
        for nb in rev.get(sid, []):
            path, _name = _symbol_path(repo, project_id, nb)
            if not path or path in seed_set:
                continue
            scope, _ = classify_scope(path)
            if scope == "out_of_scope":
                continue
            low = path.lower()
            if not (low.endswith("main.py") or low.endswith("router.py") or low.endswith("__init__.py")):
                continue
            if ledger.upsert_change(
                "wire",
                change_entry(
                    path=path,
                    why="Imports a seed module (registration / DI / router include)",
                    change="Keep the import/registration in sync with the seed change",
                ),
            ):
                grew = True

    modify_paths = {
        _norm(e.get("path") or "")
        for e in (ledger.task_ledger.get("change_set") or {}).get("modify") or []
    }
    extra = silent_dependents(
        project_id=project_id,
        modify_paths=modify_paths,
        indexed=indexed,
        repo=repo,
        request=ledger.original_request,
    )
    for path in extra:
        if path in modify_paths:
            continue
        if is_test_file(path):
            if ledger.upsert_change(
                "modify",
                change_entry(
                    path=path,
                    why="Test covering a modified production file",
                    change="Extend tests for the new behavior",
                ),
            ):
                grew = True
        elif path.lower().endswith(("config.py", ".env.example", "settings.py")):
            if ledger.upsert_change(
                "modify",
                change_entry(
                    path=path,
                    why="Settings/env analog for the new behavior",
                    change="Add the setting the feature needs, matching neighboring config style",
                ),
            ):
                grew = True
        else:
            if ledger.upsert_change("read", read_entry(path=path, why="Silent dependent (config/wiring)")):
                grew = True

    audit_layers(ledger, indexed=indexed, seed_paths=seed_paths)
    for entry in propose_creates(ledger, indexed):
        if ledger.upsert_change("create", entry):
            grew = True
    if coerce_existing_creates(ledger, indexed):
        grew = True
    for entry in propose_wires(ledger, indexed):
        if ledger.upsert_change("wire", entry):
            grew = True
    for entry in propose_layer_modifies(ledger, indexed):
        if ledger.upsert_change("modify", entry):
            grew = True
    audit_layers(ledger, indexed=indexed, seed_paths=seed_paths)

    # Placement questions when analog missing for a missing applicable layer
    for layer in ("service", "persistence", "api", "model"):
        state = str((ledger.task_ledger.get("layer_coverage") or {}).get(layer, {}).get("state") or "")
        if state != "missing":
            continue
        concern = no_analog_concern(layer, indexed)
        if not concern:
            continue
        decisions = ledger.task_ledger.setdefault("open_decisions", [])
        if not any(str(d.get("id")) == concern["id"] for d in decisions):
            decisions.append(concern)

    if not grew:
        ledger.task_ledger["change_set_fixed_point"] = True
    else:
        ledger.task_ledger["change_set_fixed_point"] = False
    return grew


def expand_until_fixed_point(
    ledger: PlanningLedger,
    *,
    project_id: str,
    repo: Any,
    seed_hits: list[dict[str, Any]],
    indexed_files: set[str] | None = None,
    max_passes: int = 32,
) -> None:
    """Repeat expansion until a pass adds zero paths. max_passes is anti-loop, not a file cap."""
    indexed = indexed_files or indexed_path_set(repo.list_files(project_id) if hasattr(repo, "list_files") else [])
    for _ in range(max(1, max_passes)):
        grew = expand(
            ledger,
            project_id=project_id,
            repo=repo,
            seed_hits=seed_hits,
            indexed_files=indexed,
        )
        if not grew:
            ledger.task_ledger["change_set_fixed_point"] = True
            return
    ledger.task_ledger["change_set_fixed_point"] = True
