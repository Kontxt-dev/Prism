"""Changed-path resolver + graph neighbors. No path-regex discovery."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from app.config import settings
from app.core.exceptions import ConflictError, ValidationError
from app.project_eval.paths import has_vendor_component, matches_prefix, posix_path

DEFAULT_BRANCH_FALLBACK = "main"
_GRAPH_NEIGHBOR_TYPES = frozenset({"CALLS", "IMPORTS", "TESTS", "USES", "ROUTE_HANDLES"})


def norm_edge_type(raw: Any) -> str:
    return str(raw or "").strip().upper()


def resolve_base_ref(
    *,
    requested: str | None,
    github_default_branch: str | None,
    origin_head: str | None,
) -> str:
    if requested and requested.strip():
        return requested.strip()
    if github_default_branch and github_default_branch.strip():
        return github_default_branch.strip()
    if origin_head and origin_head.strip():
        return origin_head.strip()
    return DEFAULT_BRANCH_FALLBACK


def overlay_changed_paths(
    *,
    overlay_hashes: dict[str, str],
    parent_hashes: dict[str, str],
    agent_paths: list[str] | None = None,
) -> list[str]:
    changed: set[str] = set()
    for path, digest in overlay_hashes.items():
        p = posix_path(path)
        if has_vendor_component(p):
            continue
        if parent_hashes.get(p) != digest:
            changed.add(p)
    for path in parent_hashes:
        p = posix_path(path)
        if p not in overlay_hashes and not has_vendor_component(p):
            # deleted in overlay — still a change
            changed.add(p)
    for path in agent_paths or []:
        p = posix_path(path)
        if p and not has_vendor_component(p):
            changed.add(p)
    return sorted(changed)


def filter_prefixes(paths: list[str], prefixes: list[str] | None) -> list[str]:
    return [p for p in paths if matches_prefix(p, prefixes)]


def neighbor_paths(
    *,
    seed_paths: list[str],
    edges: list[dict[str, Any]],
    symbols: list[dict[str, Any]],
    cap: int | None = None,
) -> list[str]:
    """1-hop neighbors via CALLS/IMPORTS/TESTS. Cap includes seeds first."""
    limit = cap if cap is not None else int(settings.project_eval_neighbor_cap)
    by_id = {str(row.get("symbol_id")): row for row in symbols}
    by_qname = {str(row.get("qualified_name")): row for row in symbols}
    seeds = {posix_path(p) for p in seed_paths}
    seed_ids = {
        str(row.get("symbol_id"))
        for row in symbols
        if posix_path(str(row.get("file_path") or "")) in seeds
    }
    extra: list[str] = []
    seen = set(seeds)
    for edge in edges:
        etype = norm_edge_type(edge.get("edge_type"))
        if etype not in _GRAPH_NEIGHBOR_TYPES:
            continue
        src = str(edge.get("from_symbol_id") or "")
        dst = str(edge.get("to_symbol_id") or "")
        if src not in seed_ids and dst not in seed_ids:
            continue
        other = dst if src in seed_ids else src
        row = by_id.get(other) or by_qname.get(str(edge.get("to_qualified_name") or ""))
        if not row:
            continue
        path = posix_path(str(row.get("file_path") or ""))
        if not path or path in seen or has_vendor_component(path):
            continue
        seen.add(path)
        extra.append(path)
        if len(extra) >= limit:
            break
    return extra


def two_hop_calls(
    *,
    seed_qnames: list[str],
    edges: list[dict[str, Any]],
    symbols: list[dict[str, Any]],
    depth: int = 2,
) -> list[tuple[str, str]]:
    id_to_qname = {
        str(row.get("symbol_id")): str(row.get("qualified_name") or "")
        for row in symbols
    }
    qname_to_id = {v: k for k, v in id_to_qname.items() if v}
    frontier = {qname_to_id[q] for q in seed_qnames if q in qname_to_id}
    seen = set(frontier)
    pairs: list[tuple[str, str]] = []
    for _ in range(max(1, depth)):
        nxt: set[str] = set()
        for edge in edges:
            if norm_edge_type(edge.get("edge_type")) != "CALLS":
                continue
            src = str(edge.get("from_symbol_id") or "")
            dst = str(edge.get("to_symbol_id") or "")
            if src not in frontier:
                continue
            src_q = id_to_qname.get(src) or ""
            dst_q = id_to_qname.get(dst) or str(edge.get("to_qualified_name") or "")
            if src_q and dst_q:
                pairs.append((src_q, dst_q))
            if dst and dst not in seen:
                seen.add(dst)
                nxt.add(dst)
        frontier = nxt
        if not frontier:
            break
    return pairs


def require_diff_source(
    *,
    overlay_ready: bool,
    agent_connected: bool,
    github_clone: bool,
    head_ref: str | None,
) -> None:
    if overlay_ready or agent_connected:
        return
    if github_clone:
        if not (head_ref or "").strip():
            raise ValidationError("Connect the desktop agent or pass a branch")
        return
    raise ConflictError("Eval needs a desktop agent, an overlay, or a GitHub branch")
