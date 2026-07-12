"""Leiden / Louvain community detection on symbol graphs."""

from __future__ import annotations

from typing import Any

import networkx as nx


def detect_communities(
    nodes: list[str],
    edges: list[tuple[str, str]],
    *,
    max_fraction: float = 0.25,
    min_split_size: int = 10,
) -> dict[str, int]:
    """
    Cluster symbols into communities. Returns node_id -> community_id.
    Uses Leiden when graspologic is available, else Louvain.
    """
    if not nodes:
        return {}

    g = nx.Graph()
    for nid in nodes:
        g.add_node(nid)
    for src, tgt in edges:
        if src in g and tgt in g:
            g.add_edge(src, tgt)

    if g.number_of_edges() == 0:
        return {n: i for i, n in enumerate(sorted(nodes))}

    partition = _run_leiden_or_louvain(g)
    communities: dict[int, list[str]] = {}
    for nid, cid in partition.items():
        communities.setdefault(cid, []).append(nid)

    isolates = [n for n in g.nodes if g.degree(n) == 0]
    next_id = max(communities.keys(), default=-1) + 1
    for node in isolates:
        communities[next_id] = [node]
        partition[node] = next_id
        next_id += 1

    max_size = max(min_split_size, int(g.number_of_nodes() * max_fraction))
    final: list[list[str]] = []
    for comm_nodes in communities.values():
        if len(comm_nodes) > max_size:
            final.extend(_split_community(g, comm_nodes))
        else:
            final.append(comm_nodes)

    final.sort(key=len, reverse=True)
    result: dict[str, int] = {}
    for i, comm_nodes in enumerate(final):
        for nid in comm_nodes:
            result[nid] = i
    return result


def _run_leiden_or_louvain(g: nx.Graph) -> dict[str, int]:
    connected = [n for n in g.nodes if g.degree(n) > 0]
    if not connected:
        return {n: 0 for n in g.nodes}
    sub = g.subgraph(connected)

    try:
        from graspologic.partition import leiden

        raw: dict[str, int] = leiden(sub)
    except Exception:
        try:
            from networkx.algorithms import community

            groups = community.louvain_communities(sub, seed=42)
            raw = {}
            for i, group in enumerate(groups):
                for node in group:
                    raw[node] = i
        except Exception:
            raw = {n: 0 for n in sub.nodes}

    for n in g.nodes:
        if n not in raw:
            raw[n] = max(raw.values(), default=0) + 1
    return raw


def _split_community(g: nx.Graph, nodes: list[str]) -> list[list[str]]:
    sub = g.subgraph(nodes)
    if sub.number_of_edges() == 0:
        return [[n] for n in sorted(nodes)]
    try:
        from graspologic.partition import leiden

        sub_part: dict[str, int] = leiden(sub)
        groups: dict[int, list[str]] = {}
        for node, cid in sub_part.items():
            groups.setdefault(cid, []).append(node)
        if len(groups) <= 1:
            return [sorted(nodes)]
        return [sorted(v) for v in groups.values()]
    except Exception:
        return [sorted(nodes)]


def cohesion_score(g: nx.Graph, community_nodes: list[str]) -> float:
    n = len(community_nodes)
    if n <= 1:
        return 1.0
    sub = g.subgraph(community_nodes)
    actual = sub.number_of_edges()
    possible = n * (n - 1) / 2
    return round(actual / possible, 2) if possible > 0 else 0.0


def community_labels(
    g: nx.Graph,
    communities: dict[str, int],
    node_meta: dict[str, dict[str, Any]],
) -> dict[int, str]:
    """Pick a representative label per community (highest-degree symbol)."""
    by_comm: dict[int, list[str]] = {}
    for nid, cid in communities.items():
        by_comm.setdefault(cid, []).append(nid)

    labels: dict[int, str] = {}
    for cid, nids in by_comm.items():
        best = max(nids, key=lambda n: g.degree(n) if n in g else 0)
        meta = node_meta.get(best, {})
        labels[cid] = meta.get("qualified_name") or meta.get("name") or f"Community {cid}"
    return labels
