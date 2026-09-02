"""Unbounded CHANGE SET closure: graph walk + silent dependents + layer auditor.

No hop cap and no pack_budget. High-degree hub symbols are not expanded
so a shared utility does not pull in the whole repository.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from app.intelligence.artifact_cache import get_graph_adjacency, set_graph_adjacency
from app.intelligence.dependency_aware import _DEP_EDGE_TYPES
from app.intelligence.test_paths import guess_mirror_test_paths, is_test_file
from app.planning.analog_paths import indexed_path_set, propose_creates, propose_wires
from app.planning.completeness import coerce_existing_creates
from app.planning.constraints import parse_constraints, select_promotions
from app.planning.file_cards import enrich_file_cards
from app.planning.grounding import package_envelope
from app.planning.ledger import (
    LAYER_KEYS,
    PlanningLedger,
    change_entry,
    read_entry,
)
from app.planning.repo_profile import attach_repo_profile, profile_from_ledger

_HUB_DEGREE_FLOOR = 8

_SUFFIX_LANG = {
    ".py": "python",
    ".go": "go",
    ".java": "java",
    ".rb": "ruby",
    ".php": "php",
    ".cs": "csharp",
    ".rs": "rust",
    ".kt": "kotlin",
    ".swift": "swift",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".js": "javascript",
    ".jsx": "javascript",
    ".vue": "javascript",
    ".scala": "scala",
}


def _norm(path: str) -> str:
    return (path or "").replace("\\", "/").strip()


def language_from_suffix(path: str) -> str:
    return _SUFFIX_LANG.get(Path(_norm(path)).suffix.lower(), "")


def infer_file_domain(path: str) -> str | None:
    n = _norm(path)
    suffix = Path(n).suffix.lower()
    if is_test_file(n):
        return "test"
    parts = [x for x in str(Path(n).parent).replace("\\", "/").split("/") if x]
    low_parts = [x.lower() for x in parts]
    if "api" in low_parts or ("routes" in low_parts and suffix not in {".tsx", ".jsx", ".vue"}):
        return "api"
    if "frontend" in low_parts or "components" in low_parts or suffix in {".tsx", ".jsx", ".vue"}:
        return "frontend"
    if "db" in low_parts or "models" in low_parts or "entities" in low_parts:
        return "database"
    stem = Path(n).stem.lower()
    name = Path(n).name.lower()
    if stem in {"config", "settings"} or name.endswith(".env.example"):
        return "config"
    return None


def classify_scope(
    path: str,
    *,
    envelope: set[str] | None = None,
    extra_in: set[str] | None = None,
) -> tuple[str, str]:
    """Return (in_scope|out_of_scope, reason). Envelope comes from seed/grounded prefixes."""
    n = _norm(path)
    if extra_in and n in extra_in:
        return "in_scope", ""
    if envelope:
        top = n.split("/")[0] if "/" in n else ""
        if top and top not in envelope:
            return "out_of_scope", f"outside package envelope ({','.join(sorted(envelope))})"
    return "in_scope", ""


def hub_ids_from_adjacency(
    fwd: dict[str, list[str]],
    rev: dict[str, list[str]],
    *,
    seed_ids: set[str],
    floor: int = _HUB_DEGREE_FLOOR,
) -> set[str]:
    ids = set(fwd) | set(rev)
    degrees: dict[str, int] = {}
    for sid in ids:
        degrees[sid] = len(set(fwd.get(sid) or [])) + len(set(rev.get(sid) or []))
    if not degrees:
        return set()
    max_d = max(degrees.values())
    thresh = max(floor, int(0.75 * max_d)) if max_d >= floor else floor
    return {sid for sid, d in degrees.items() if d >= thresh and sid not in seed_ids}


def is_hub_symbol(name: str, *, hub_ids: set[str] | None = None, symbol_id: str = "") -> bool:
    if hub_ids is not None and symbol_id:
        return symbol_id in hub_ids
    return False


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
    classify: Callable[[str], tuple[str, str]] | None = None,
    fwd: dict[str, list[str]] | None = None,
    rev: dict[str, list[str]] | None = None,
) -> tuple[set[str], dict[str, str], dict[str, list[str]]]:
    """BFS with no hop cap. Returns (in_scope_paths, out_of_scope{path:reason}, path->symbols)."""
    if fwd is None or rev is None:
        fwd, rev = build_adjacency(edges or [])
    seed_ids = {s for s in seed_symbol_ids if s}
    seed_paths: list[str] = []
    for sid in seed_ids:
        path, _name = _symbol_path(repo, project_id, sid)
        if path:
            seed_paths.append(path)
    envelope = package_envelope(seed_paths)
    extra_in = set(seed_paths)
    if classify is None:
        classify = lambda p, _e=envelope, _x=extra_in: classify_scope(p, envelope=_e, extra_in=_x)
    hubs = hub_ids_from_adjacency(fwd, rev, seed_ids=seed_ids)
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
            if sid in hubs and sid not in seed_ids:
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
    file_domains: dict[str, str] | None = None,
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
    _ = blob  # config sweep removed — reasoner uses tools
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
    """Exact-identifier hits whose stem is a request token. No filename catalogs."""
    extra: set[str] = set()
    blob = (request or "").strip()
    if not blob or repo is None:
        return extra
    from app.planning.grounding import compact, distinctive_tokens, is_high_df_token

    tokens = [t for t in distinctive_tokens(blob) if not is_high_df_token(t)]
    want = {compact(t) for t in tokens if t}
    if not want:
        return extra
    rows: list[dict[str, Any]] = []
    if hasattr(repo, "search_exact_identifiers"):
        try:
            rows.extend(repo.search_exact_identifiers(project_id, tokens[:8], limit=12) or [])
        except Exception:
            pass
    for row in rows:
        path = _norm(str(row.get("file_path") or row.get("path") or ""))
        if path in indexed and compact(Path(path).stem) in want:
            extra.add(path)
    return extra


def _dir_parts(path: str) -> list[str]:
    parent = str(Path(_norm(path)).parent).replace("\\", "/")
    if parent in {".", ""}:
        return []
    return [x.lower() for x in parent.split("/") if x]


def _layer_for_path(path: str, profile: dict[str, Any] | None = None) -> str | None:
    orig = _norm(path)
    p = orig.lower()
    suffix = Path(orig).suffix.lower().lstrip(".")
    stem = Path(orig).stem.lower()
    dirs = _dir_parts(orig)
    if is_test_file(p):
        return "tests"
    if suffix in {"tsx", "jsx", "vue"} and any(d in dirs for d in ("routes", "pages", "views", "components")):
        return "ui"
    if "models" in dirs or "entities" in dirs or stem in {"models", "model"}:
        return "model"
    if "repositories" in dirs or "repository" in dirs or "dao" in dirs:
        return "persistence"
    if "services" in dirs or stem == "service" or stem.endswith("_service"):
        return "service"
    if "api" in dirs or "routers" in dirs or (suffix == "py" and "routes" in dirs):
        return "api"
    if "worker" in stem or "queue" in stem or "workers" in dirs or "queues" in dirs:
        return "worker"
    if stem in {"config", "settings"} or Path(orig).name.lower().endswith(".env.example"):
        return "config"
    if "schemas" in dirs or "types" in dirs:
        return "types"
    if "stores" in dirs:
        return "ui"
    if "frontend" in dirs or "components" in dirs or suffix in {"tsx", "jsx", "vue"}:
        return "ui"
    if stem in {"__init__", "index", "router", "mod"}:
        return "wiring"
    if suffix == "py" and stem in {"main", "app"}:
        return "wiring"
    if suffix == "md":
        return "docs"
    _ = profile
    return None


def _index_has_layer(indexed: set[str], key: str, profile: dict[str, Any] | None) -> bool:
    return any(_layer_for_path(p, profile) == key for p in indexed)


def audit_layers(
    ledger: PlanningLedger,
    *,
    indexed: set[str],
    seed_paths: list[str],
    profile: dict[str, Any] | None = None,
) -> None:
    """Informational coverage. Absent clusters are N/A, never a compose blocker."""
    cs = ledger.task_ledger.get("change_set") or {}
    all_paths = set()
    for bucket in ("modify", "create", "wire", "read"):
        for e in cs.get(bucket) or []:
            all_paths.add(_norm(str(e.get("path") or "")))
    all_paths |= {_norm(p) for p in seed_paths}
    creates = [_norm(str(e.get("path") or "")) for e in (cs.get("create") or []) if e.get("path")]

    profile = profile or profile_from_ledger(ledger, indexed)
    present: dict[str, list[str]] = {k: [] for k in LAYER_KEYS}
    for path in all_paths:
        layer = _layer_for_path(path, profile)
        if layer:
            present[layer].append(path)

    coverage: dict[str, dict[str, str]] = {}
    for key in LAYER_KEYS:
        paths = present.get(key) or []
        if paths:
            reason = f"paths: {', '.join(sorted(paths)[:4])}"
            coverage[key] = {"state": "covered", "reason": reason}
            continue
        analog = _index_has_layer(indexed, key, profile)
        if key == "wiring" and not creates:
            coverage[key] = {"state": "not_applicable", "reason": "no new module to register"}
            continue
        if key == "tests" and not any(is_test_file(p) for p in indexed):
            coverage[key] = {"state": "not_applicable", "reason": "no test analog in index"}
            continue
        if key == "docs":
            coverage[key] = {"state": "not_applicable", "reason": "docs not required for this change"}
            continue
        if not analog:
            coverage[key] = {"state": "not_applicable", "reason": f"no {key} analog in index"}
            continue
        coverage[key] = {"state": "not_applicable", "reason": f"{key} not required for this change"}
    ledger.task_ledger["layer_coverage"] = coverage


def path_graph_distances(
    *,
    seed_paths: list[str],
    fwd: dict[str, list[str]],
    rev: dict[str, list[str]],
    repo: Any,
    project_id: str,
) -> tuple[dict[str, int], dict[str, list[str]]]:
    """Compact path-level neighbors + hops from seeds. Cached on ledger.progress."""
    from collections import defaultdict, deque

    path_of: dict[str, str] = {}

    def p_of(sid: str) -> str:
        if sid not in path_of:
            path, _name = _symbol_path(repo, project_id, sid)
            path_of[sid] = _norm(path)
        return path_of[sid]

    neighbors: dict[str, set[str]] = defaultdict(set)
    for src, nbs in list(fwd.items()) + list(rev.items()):
        p1 = p_of(src)
        if not p1:
            continue
        for nb in nbs:
            p2 = p_of(nb)
            if p2 and p2 != p1:
                neighbors[p1].add(p2)
                neighbors[p2].add(p1)
    dist: dict[str, int] = {}
    q: deque[str] = deque()
    for p in seed_paths:
        n = _norm(p)
        if n and n not in dist:
            dist[n] = 0
            q.append(n)
    while q:
        cur = q.popleft()
        for nb in neighbors.get(cur, ()):
            if nb not in dist:
                dist[nb] = dist[cur] + 1
                q.append(nb)
    compact = {k: sorted(v)[:16] for k, v in neighbors.items()}
    return dist, compact


def expand(
    ledger: PlanningLedger,
    *,
    project_id: str,
    repo: Any,
    seed_hits: list[dict[str, Any]],
    indexed_files: set[str] | None = None,
) -> bool:
    """Fixed-point expansion. Returns True if CHANGE SET grew."""
    from app.planning.constraints import winner_paths

    indexed = indexed_files or indexed_path_set(repo.list_files(project_id) if hasattr(repo, "list_files") else [])
    grew = False
    ledger.progress["indexed_paths"] = sorted(indexed)
    # Seeds come from the reasoner tool loop — do not re-run tier-1 grounding here.
    merged: list[dict[str, Any]] = list(seed_hits or [])
    seen_paths: set[str] = set()
    for h in merged:
        p = _norm(str(h.get("file_path") or h.get("path") or ""))
        if p:
            seen_paths.add(p)
    for path in winner_paths(ledger):
        n = _norm(str(path))
        if n and n not in seen_paths:
            merged.append({"file_path": n, "path": n})
            seen_paths.add(n)
    seed_hits = merged
    seed_ids = [str(h.get("symbol_id") or "") for h in seed_hits if h.get("symbol_id")]
    seed_paths = [_norm(str(h.get("file_path") or h.get("path") or "")) for h in seed_hits]
    seed_paths = [p for p in seed_paths if p]
    langs: dict[str, str] = dict(ledger.progress.get("file_languages") or {})
    domains: dict[str, str] = dict(ledger.progress.get("file_domains") or {})
    if repo is not None and hasattr(repo, "list_files"):
        try:
            for row in repo.list_files(project_id) or []:
                if not isinstance(row, dict):
                    continue
                p = _norm(str(row.get("path") or row.get("file_path") or ""))
                if not p:
                    continue
                lang = str(row.get("language") or "") or language_from_suffix(p)
                if lang:
                    langs[p] = lang
                domain = str(row.get("domain") or "") or (infer_file_domain(p) or "")
                if domain:
                    domains[p] = domain
        except Exception:
            pass
    if not langs:
        langs = {p: language_from_suffix(p) for p in indexed if language_from_suffix(p)}
    if not domains:
        domains = {p: d for p in indexed if (d := infer_file_domain(p))}
    if langs:
        ledger.progress["file_languages"] = langs
    if domains:
        ledger.progress["file_domains"] = domains
    extra_in = set(seed_paths) | {_norm(p) for p in (ledger.progress.get("grounded_paths") or []) if p}
    envelope = package_envelope(list(extra_in))
    fwd, rev = load_adjacency(repo, project_id)

    in_scope, out_of_scope, path_symbols = walk_unbounded(
        project_id=project_id,
        seed_symbol_ids=seed_ids,
        repo=repo,
        classify=lambda p: classify_scope(p, envelope=envelope, extra_in=extra_in),
        fwd=fwd,
        rev=rev,
    )
    ledger.progress["graph_frontier"] = sorted(in_scope)
    ledger.progress["out_of_scope"] = dict(out_of_scope)
    generation = 0
    if repo is not None and hasattr(repo, "get_last_index_generation"):
        try:
            generation = int(repo.get_last_index_generation(project_id) or 0)
        except Exception:
            generation = 0
    if ledger.progress.get("index_generation") != generation or not ledger.progress.get("graph_distance"):
        dist, neighbors = path_graph_distances(
            seed_paths=seed_paths,
            fwd=fwd,
            rev=rev,
            repo=repo,
            project_id=project_id,
        )
        ledger.progress["index_generation"] = generation
        ledger.progress["graph_distance"] = dist
        ledger.progress["path_neighbors"] = neighbors
    profile = attach_repo_profile(ledger, project_id=project_id, indexed=indexed, repo=repo)
    constraints = parse_constraints(ledger)
    promotions = select_promotions(
        seed_paths=seed_paths,
        in_scope=in_scope,
        ledger=ledger,
        constraints=constraints,
        indexed=indexed,
    )
    seed_set = set(seed_paths)
    seed_evidence: dict[str, str] = {}
    for h in seed_hits:
        p = _norm(str(h.get("file_path") or h.get("path") or ""))
        if not p:
            continue
        start = h.get("start_line")
        end = h.get("end_line") or start
        if start:
            seed_evidence[p] = f"{p}:{start}-{end}"
        else:
            seed_evidence[p] = p

    def _upsert_promoted(path: str, *, seed: bool) -> None:
        nonlocal grew
        if path not in extra_in:
            scope, _reason = classify_scope(path, envelope=envelope, extra_in=extra_in)
            if scope == "out_of_scope":
                return
        bucket = promotions.get(path)
        if not bucket:
            return
        if bucket == "read":
            if ledger.upsert_change(
                "read",
                read_entry(path=path, why="retrieval analog" if seed else "graph analog"),
            ):
                grew = True
            return
        why = (
            "Grounded implementation location"
            if seed
            else "Graph dependent of a seed symbol (unbounded closure)"
        )
        change = (
            "Adapt this file to the requested feature"
            if seed
            else "Update for signature/behavior changes from the seed"
        )
        if ledger.upsert_change(
            "modify",
            change_entry(
                path=path,
                symbols=path_symbols.get(path) or [],
                why=why,
                change=change,
                evidence=seed_evidence.get(path) or path,
            ),
        ):
            grew = True

    for path in seed_paths:
        _upsert_promoted(path, seed=True)

    for path in sorted(in_scope):
        if path in seed_set:
            continue
        _upsert_promoted(path, seed=False)

    from app.planning.constraints import is_generated_path, promotion_tier0_paths

    for path in sorted(promotion_tier0_paths(ledger)):
        n = _norm(path)
        if not n or n not in indexed or is_generated_path(n):
            continue
        promotions[n] = "modify"
        extra_in.add(n)
        _upsert_promoted(n, seed=True)

    for sid in seed_ids:
        for nb in rev.get(sid, []):
            path, _name = _symbol_path(repo, project_id, nb)
            if not path or path in seed_set:
                continue
            if ledger.upsert_change(
                "wire",
                change_entry(
                    path=path,
                    why="Imports a seed module (registration / include)",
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
        file_domains=domains,
    )
    for path in extra:
        if path in modify_paths:
            continue
        domain = str(domains.get(path) or infer_file_domain(path) or "").lower()
        stem = Path(path).stem.lower()
        name = Path(path).name.lower()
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
        elif domain == "config" or stem in {"config", "settings"} or name.endswith(".env.example"):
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
            why = "Indexed dependent of a modified file"
            if ledger.upsert_change("read", read_entry(path=path, why=why)):
                grew = True

    audit_layers(ledger, indexed=indexed, seed_paths=seed_paths, profile=profile)
    for entry in propose_creates(ledger, indexed):
        if ledger.upsert_change("create", entry):
            grew = True
    if coerce_existing_creates(ledger, indexed):
        grew = True
    for entry in propose_wires(ledger, indexed, repo=repo, project_id=project_id):
        if ledger.upsert_change("wire", entry):
            grew = True
    audit_layers(ledger, indexed=indexed, seed_paths=seed_paths, profile=profile)
    enrich_file_cards(ledger, repo=repo, project_id=project_id)

    from app.planning.normalize_change_set import normalize_change_set

    if normalize_change_set(ledger, indexed, repo=repo, project_id=project_id):
        grew = True

    if not grew:
        ledger.task_ledger["change_set_fixed_point"] = True
    else:
        ledger.task_ledger["change_set_fixed_point"] = False
    return grew


def expand_once(
    ledger: PlanningLedger,
    *,
    project_id: str,
    repo: Any,
    seed_hits: list[dict[str, Any]],
    indexed_files: set[str] | None = None,
) -> None:
    """Single bounded graph closure pass from reasoner seeds."""
    indexed = indexed_files or indexed_path_set(repo.list_files(project_id) if hasattr(repo, "list_files") else [])
    expand(
        ledger,
        project_id=project_id,
        repo=repo,
        seed_hits=seed_hits,
        indexed_files=indexed,
    )
    ledger.task_ledger["change_set_fixed_point"] = True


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
