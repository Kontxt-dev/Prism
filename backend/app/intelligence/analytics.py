"""Graph analytics: god nodes, surprising connections, suggested questions, diff."""

from __future__ import annotations

from typing import Any

import networkx as nx

from app.core.enums import EdgeConfidence, EdgeType
from app.intelligence.cluster import cohesion_score

_STRUCTURAL_RELATIONS = frozenset(
    {EdgeType.IMPORTS, EdgeType.CONTAINS, EdgeType.METHOD, "imports_from", "contains", "method"}
)


def build_networkx_graph(
    symbols: list[dict[str, Any]],
    edges: list[dict[str, Any]],
) -> tuple[nx.Graph, dict[str, dict[str, Any]]]:
    meta = {s["symbol_id"]: s for s in symbols}
    g = nx.Graph()
    for sym in symbols:
        g.add_node(sym["symbol_id"], **{k: v for k, v in sym.items() if k != "symbol_id"})
    for edge in edges:
        src = edge.get("from_symbol_id")
        tgt = edge.get("to_symbol_id")
        if not src or not tgt or src not in g or tgt not in g:
            continue
        attrs = {k: v for k, v in edge.items() if k not in ("from_symbol_id", "to_symbol_id")}
        attrs["_src"] = src
        attrs["_tgt"] = tgt
        g.add_edge(src, tgt, **attrs)
    return g, meta


def build_digraph(
    symbols: list[dict[str, Any]],
    edges: list[dict[str, Any]],
) -> nx.DiGraph:
    """Directed graph for personalized PageRank (call/import direction preserved)."""
    g = nx.DiGraph()
    for sym in symbols:
        sid = sym.get("symbol_id")
        if sid:
            g.add_node(sid)
    for edge in edges:
        src = edge.get("from_symbol_id")
        tgt = edge.get("to_symbol_id")
        if not src or not tgt:
            continue
        if src not in g:
            g.add_node(src)
        if tgt not in g:
            g.add_node(tgt)
        g.add_edge(src, tgt, edge_type=edge.get("edge_type"))
    return g


def god_nodes(g: nx.Graph, meta: dict[str, dict], top_n: int = 10) -> list[dict[str, Any]]:
    degree = dict(g.degree())
    ranked = sorted(degree.items(), key=lambda x: x[1], reverse=True)
    result: list[dict[str, Any]] = []
    for nid, deg in ranked:
        if _is_hub_node(g, meta.get(nid, {})):
            continue
        m = meta.get(nid, {})
        result.append(
            {
                "symbol_id": nid,
                "qualified_name": m.get("qualified_name", nid),
                "file_path": m.get("file_path"),
                "kind": m.get("kind"),
                "edge_count": deg,
                "community_id": m.get("community_id"),
            }
        )
        if len(result) >= top_n:
            break
    return result


def surprising_connections(
    g: nx.Graph,
    meta: dict[str, dict],
    communities: dict[str, int],
    top_n: int = 10,
) -> list[dict[str, Any]]:
    node_community = communities
    candidates: list[dict[str, Any]] = []

    for u, v, data in g.edges(data=True):
        relation = data.get("edge_type", "")
        if relation in _STRUCTURAL_RELATIONS:
            continue
        mu, mv = meta.get(u, {}), meta.get(v, {})
        if not mu.get("file_path") or not mv.get("file_path"):
            continue
        if mu["file_path"] == mv["file_path"]:
            continue

        score, reasons = _surprise_score(g, u, v, data, node_community, mu, mv)
        src_id = data.get("_src", u)
        tgt_id = data.get("_tgt", v)
        candidates.append(
            {
                "_score": score,
                "from_symbol_id": src_id,
                "to_symbol_id": tgt_id,
                "from_name": meta.get(src_id, {}).get("qualified_name", src_id),
                "to_name": meta.get(tgt_id, {}).get("qualified_name", tgt_id),
                "from_file": meta.get(src_id, {}).get("file_path"),
                "to_file": meta.get(tgt_id, {}).get("file_path"),
                "edge_type": relation,
                "confidence_label": data.get("confidence_label", EdgeConfidence.EXTRACTED),
                "why": "; ".join(reasons) if reasons else "cross-file connection",
            }
        )

    candidates.sort(key=lambda x: x["_score"], reverse=True)
    for c in candidates:
        c.pop("_score", None)
    return candidates[:top_n]


def suggest_questions(
    g: nx.Graph,
    meta: dict[str, dict],
    communities: dict[str, int],
    community_labels_map: dict[int, str],
    top_n: int = 7,
) -> list[dict[str, Any]]:
    questions: list[dict[str, Any]] = []

    for u, v, data in g.edges(data=True):
        if data.get("confidence_label") == EdgeConfidence.AMBIGUOUS:
            ul = meta.get(u, {}).get("qualified_name", u)
            vl = meta.get(v, {}).get("qualified_name", v)
            questions.append(
                {
                    "type": "ambiguous_edge",
                    "question": f"What is the exact relationship between `{ul}` and `{vl}`?",
                    "why": f"Edge tagged AMBIGUOUS (type: {data.get('edge_type', 'related')}).",
                }
            )

    if g.number_of_edges() > 0:
        betweenness = nx.betweenness_centrality(g)
        bridges = sorted(
            [(n, s) for n, s in betweenness.items() if not _is_hub_node(g, meta.get(n, {})) and s > 0],
            key=lambda x: x[1],
            reverse=True,
        )[:3]
        for nid, score in bridges:
            label = meta.get(nid, {}).get("qualified_name", nid)
            cid = communities.get(nid)
            comm_label = community_labels_map.get(cid, f"Community {cid}") if cid is not None else "unknown"
            neighbor_comms = {
                communities.get(n)
                for n in g.neighbors(nid)
                if communities.get(n) != cid
            }
            if neighbor_comms:
                other = [community_labels_map.get(c, f"Community {c}") for c in neighbor_comms]
                questions.append(
                    {
                        "type": "bridge_node",
                        "question": f"Why does `{label}` connect `{comm_label}` to {', '.join(f'`{l}`' for l in other)}?",
                        "why": f"High betweenness centrality ({score:.3f}).",
                    }
                )

    degree = dict(g.degree())
    for nid, _ in sorted(degree.items(), key=lambda x: x[1], reverse=True)[:5]:
        if _is_hub_node(g, meta.get(nid, {})):
            continue
        inferred = [
            (u, v, d)
            for u, v, d in g.edges(nid, data=True)
            if d.get("confidence_label") == EdgeConfidence.INFERRED
        ]
        if len(inferred) >= 2:
            label = meta.get(nid, {}).get("qualified_name", nid)
            questions.append(
                {
                    "type": "verify_inferred",
                    "question": f"Are the {len(inferred)} inferred relationships involving `{label}` correct?",
                    "why": f"`{label}` has multiple INFERRED edges that need verification.",
                }
            )

    by_comm: dict[int, list[str]] = {}
    for nid, cid in communities.items():
        by_comm.setdefault(cid, []).append(nid)
    for cid, nids in by_comm.items():
        score = cohesion_score(g, nids)
        if score < 0.15 and len(nids) >= 5:
            label = community_labels_map.get(cid, f"Community {cid}")
            questions.append(
                {
                    "type": "low_cohesion",
                    "question": f"Should `{label}` be split into smaller, more focused modules?",
                    "why": f"Cohesion score {score} — weakly interconnected community.",
                }
            )

    if not questions:
        return [
            {
                "type": "no_signal",
                "question": None,
                "why": "Graph is tightly cohesive with no ambiguous or bridge signals.",
            }
        ]
    return questions[:top_n]


def graph_diff(
    old_symbols: list[dict],
    old_edges: list[dict],
    new_symbols: list[dict],
    new_edges: list[dict],
) -> dict[str, Any]:
    old_ids = {s["symbol_id"] for s in old_symbols}
    new_ids = {s["symbol_id"] for s in new_symbols}
    old_meta = {s["symbol_id"]: s for s in old_symbols}
    new_meta = {s["symbol_id"]: s for s in new_symbols}

    added = new_ids - old_ids
    removed = old_ids - new_ids

    def edge_key(e: dict) -> tuple:
        return (
            e.get("from_symbol_id"),
            e.get("to_symbol_id") or e.get("to_qualified_name"),
            e.get("edge_type"),
        )

    old_e = {edge_key(e) for e in old_edges}
    new_e = {edge_key(e) for e in new_edges}
    added_e = new_e - old_e
    removed_e = old_e - new_e

    parts = []
    if added:
        parts.append(f"{len(added)} new symbol{'s' if len(added) != 1 else ''}")
    if added_e:
        parts.append(f"{len(added_e)} new edge{'s' if len(added_e) != 1 else ''}")
    if removed:
        parts.append(f"{len(removed)} symbol{'s' if len(removed) != 1 else ''} removed")
    if removed_e:
        parts.append(f"{len(removed_e)} edge{'s' if len(removed_e) != 1 else ''} removed")

    return {
        "new_symbols": [
            {"symbol_id": sid, "qualified_name": new_meta[sid].get("qualified_name")}
            for sid in added
        ],
        "removed_symbols": [
            {"symbol_id": sid, "qualified_name": old_meta[sid].get("qualified_name")}
            for sid in removed
        ],
        "new_edges": [e for e in new_edges if edge_key(e) in added_e],
        "removed_edges": [e for e in old_edges if edge_key(e) in removed_e],
        "summary": ", ".join(parts) if parts else "no changes",
    }


def _is_hub_node(g: nx.Graph, meta: dict) -> bool:
    kind = meta.get("kind")
    if kind == "module":
        return True
    qname = meta.get("qualified_name", "")
    if g.degree(meta.get("symbol_id", "")) <= 1 and kind == "function":
        return False
    return False


def _surprise_score(
    g: nx.Graph,
    u: str,
    v: str,
    data: dict,
    node_community: dict[str, int],
    mu: dict,
    mv: dict,
) -> tuple[int, list[str]]:
    score = 0
    reasons: list[str] = []
    conf = data.get("confidence_label", EdgeConfidence.EXTRACTED)
    conf_bonus = {EdgeConfidence.AMBIGUOUS: 3, EdgeConfidence.INFERRED: 2, EdgeConfidence.EXTRACTED: 1}.get(
        conf, 1
    )
    score += conf_bonus
    if conf in (EdgeConfidence.AMBIGUOUS, EdgeConfidence.INFERRED):
        reasons.append(f"{conf} connection")

    if mu.get("file_path", "").rsplit(".", 1)[-1] != mv.get("file_path", "").rsplit(".", 1)[-1]:
        score += 1
        reasons.append("crosses file types")

    cu, cv = node_community.get(u), node_community.get(v)
    if cu is not None and cv is not None and cu != cv:
        score += 2
        reasons.append("bridges separate communities")

    deg_u, deg_v = g.degree(u), g.degree(v)
    if min(deg_u, deg_v) <= 2 and max(deg_u, deg_v) >= 5:
        score += 1
        reasons.append("peripheral node reaches hub")

    return score, reasons
