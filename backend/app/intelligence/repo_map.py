"""Personalized PageRank repository maps for architecture/feature queries."""

from __future__ import annotations

from typing import Any

import networkx as nx

from app.intelligence.analytics import build_digraph


def personalized_pagerank(
    symbols: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    *,
    personalization: dict[str, float] | None = None,
    alpha: float = 0.85,
    max_iter: int = 100,
) -> dict[str, float]:
    """Return symbol_id -> personalized PageRank score."""
    g = build_digraph(symbols, edges)
    if g.number_of_nodes() == 0:
        return {}
    personalization = {k: v for k, v in (personalization or {}).items() if k in g and v > 0}
    if not personalization:
        # Uniform seed over all nodes when no seeds are available.
        personalization = {n: 1.0 for n in g.nodes}
    try:
        ranks = nx.pagerank(g, alpha=alpha, personalization=personalization, max_iter=max_iter)
    except Exception:
        # Fallback to degree centrality if the graph is pathological.
        ranks = {n: float(d) for n, d in g.degree()}
        total = sum(ranks.values()) or 1.0
        ranks = {k: v / total for k, v in ranks.items()}
    return {str(k): float(v) for k, v in ranks.items()}


def build_repo_map(
    symbols: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    *,
    seed_symbol_ids: list[str] | None = None,
    seed_paths: list[str] | None = None,
    query_identifiers: list[str] | None = None,
    limit_files: int = 20,
    limit_symbols: int = 40,
) -> dict[str, Any]:
    """Aggregate personalized ranks into a compact file/symbol repository map."""
    personalization: dict[str, float] = {}
    path_set = {p.replace("\\", "/").lower() for p in (seed_paths or []) if p}
    ident_set = {i.lower() for i in (query_identifiers or []) if i}
    seed_ids = set(seed_symbol_ids or [])

    for sym in symbols:
        sid = sym.get("symbol_id")
        if not sid:
            continue
        weight = 0.0
        if sid in seed_ids:
            weight += 3.0
        path = (sym.get("file_path") or "").replace("\\", "/").lower()
        if path and path in path_set:
            weight += 2.0
        qname = (sym.get("qualified_name") or "").lower()
        name = (sym.get("name") or "").lower()
        for ident in ident_set:
            if ident == name or ident == qname or qname.endswith("." + ident):
                weight += 2.5
                break
            if ident in qname or ident in path:
                weight += 1.0
                break
        if weight > 0:
            personalization[sid] = weight

    ranks = personalized_pagerank(symbols, edges, personalization=personalization or None)
    meta = {s["symbol_id"]: s for s in symbols if s.get("symbol_id")}

    ranked_symbols = sorted(ranks.items(), key=lambda item: item[1], reverse=True)
    top_symbols: list[dict[str, Any]] = []
    file_scores: dict[str, float] = {}
    for sid, score in ranked_symbols[: max(limit_symbols * 3, 60)]:
        sym = meta.get(sid) or {}
        path = sym.get("file_path")
        if path:
            file_scores[path] = file_scores.get(path, 0.0) + score
        if len(top_symbols) < limit_symbols:
            top_symbols.append(
                {
                    "symbol_id": sid,
                    "qualified_name": sym.get("qualified_name"),
                    "file_path": path,
                    "kind": sym.get("kind"),
                    "score": round(score, 6),
                }
            )

    top_files = [
        {"file_path": path, "score": round(score, 6)}
        for path, score in sorted(file_scores.items(), key=lambda item: item[1], reverse=True)[
            :limit_files
        ]
    ]
    return {
        "files": top_files,
        "symbols": top_symbols,
        "seed_count": len(personalization),
    }


def seed_symbol_ids_from_hits(hits: list[dict[str, Any]], *, limit: int = 12) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for hit in hits[:limit]:
        sid = hit.get("symbol_id")
        if sid and sid not in seen:
            seen.add(sid)
            out.append(sid)
    return out
