"""Hydra-style dependency-aware retrieval over existing symbol edges."""

from __future__ import annotations

from typing import Any

from app.core.enums import EdgeType
from app.core.logging import get_logger

logger = get_logger(__name__)

_DEP_EDGE_TYPES = frozenset(
    {
        EdgeType.CALLS.value,
        EdgeType.IMPORTS.value,
        EdgeType.USES.value,
        EdgeType.INHERITS.value,
        EdgeType.EXTENDS.value,
        EdgeType.IMPLEMENTS.value,
        EdgeType.METHOD.value,
        "calls",
        "imports",
        "uses",
        "inherits",
        "extends",
        "implements",
        "method",
    }
)


def retrieve_dependencies(
    repo: Any,
    project_id: str,
    seed_symbol_ids: list[str],
    *,
    hops: int = 2,
    limit: int = 40,
) -> list[dict[str, Any]]:
    """Walk call/import/inherits edges from seed symbols (true deps).

    Returns symbol rows scored by hop proximity (closer = higher).
    """
    if not seed_symbol_ids:
        return []

    try:
        edges = repo.list_active_edges(project_id) or []
    except Exception as exc:
        logger.warning("dar.edges_failed", error=str(exc))
        return []

    # adjacency: from -> [(to, edge_type)]
    adj: dict[str, list[tuple[str, str]]] = {}
    for edge in edges:
        et = str(edge.get("edge_type") or "").lower()
        if et not in _DEP_EDGE_TYPES:
            continue
        src = edge.get("from_symbol_id")
        dst = edge.get("to_symbol_id")
        if not src or not dst:
            continue
        adj.setdefault(str(src), []).append((str(dst), et))

    visited: dict[str, int] = {}  # symbol_id -> hop
    frontier = [str(s) for s in seed_symbol_ids if s]
    for sid in frontier:
        visited[sid] = 0

    for hop in range(1, max(1, hops) + 1):
        nxt: list[str] = []
        for sid in frontier:
            for neighbor, _et in adj.get(sid, []):
                if neighbor in visited:
                    continue
                visited[neighbor] = hop
                nxt.append(neighbor)
                if len(visited) >= limit * 3:
                    break
            if len(visited) >= limit * 3:
                break
        frontier = nxt
        if not frontier:
            break

    # Drop seeds themselves from dependency list (optional keep for scoring)
    out: list[dict[str, Any]] = []
    for sid, hop in visited.items():
        if hop == 0:
            continue
        row = repo.get_symbol(project_id, sid)
        if not row:
            continue
        hit = dict(row)
        hit["score"] = 1.0 / (hop + 0.5)
        hit["dar_hop"] = hop
        channels = set(hit.get("match_channels") or [])
        channels.add("dependency")
        hit["match_channels"] = sorted(channels)
        hit["hit_id"] = hit.get("hit_id") or f"dar:{sid}"
        out.append(hit)
        if len(out) >= limit:
            break

    out.sort(key=lambda r: float(r.get("score") or 0.0), reverse=True)
    logger.info(
        "dar.retrieved",
        project_id=project_id,
        seeds=len(seed_symbol_ids),
        deps=len(out),
    )
    return out[:limit]
