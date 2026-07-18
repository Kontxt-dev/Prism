"""Multi-channel retrieval fusion, hierarchy, rerank, and diversity."""

from __future__ import annotations

import math
import re
from typing import Any

from app.intelligence.query_classify import QueryClass, QueryClassification


def weighted_rrf_merge(
    channels: dict[str, list[dict[str, Any]]],
    *,
    weights: dict[str, float],
    limit: int,
    k: int = 60,
) -> list[dict[str, Any]]:
    """Fuse ranked channel lists with weighted Reciprocal Rank Fusion."""
    scores: dict[str, float] = {}
    meta: dict[str, dict[str, Any]] = {}
    sources: dict[str, set[str]] = {}

    for channel, rows in channels.items():
        weight = float(weights.get(channel, 1.0))
        if weight <= 0:
            continue
        for rank, row in enumerate(rows, start=1):
            sid = row.get("hit_id") or row.get("symbol_id") or row.get("chunk_id")
            if not sid:
                continue
            contrib = weight * (1.0 / (k + rank))
            scores[sid] = scores.get(sid, 0.0) + contrib
            # Prefer richer symbol rows
            prev = meta.get(sid)
            if prev is None or (row.get("qualified_name") and not prev.get("qualified_name")):
                meta[sid] = row
            elif row.get("score") is not None and (
                prev.get("score") is None or float(row["score"]) > float(prev.get("score") or 0)
            ):
                # Keep path/qname from prev, update raw score metadata lightly
                merged = dict(prev)
                merged["score"] = row.get("score")
                meta[sid] = merged
            sources.setdefault(sid, set()).add(channel)

    ordered = sorted(scores.items(), key=lambda item: item[1], reverse=True)
    out: list[dict[str, Any]] = []
    for sid, score in ordered[: limit * 3]:
        row = meta.get(sid)
        if not row:
            continue
        hit = dict(row)
        hit["score"] = score
        hit["match_channels"] = sorted(sources.get(sid, set()))
        out.append(hit)
    return out


def hierarchical_boost(
    rows: list[dict[str, Any]],
    *,
    preferred_paths: set[str],
    boost: float = 0.15,
) -> list[dict[str, Any]]:
    """Boost symbols in file-localized paths (file → symbol hierarchy)."""
    if not preferred_paths or not rows:
        return rows
    normalized = {p.replace("\\", "/").lower() for p in preferred_paths}
    boosted: list[dict[str, Any]] = []
    for row in rows:
        path = (row.get("file_path") or "").replace("\\", "/").lower()
        hit = dict(row)
        score = float(hit.get("score") or 0.0)
        if path in normalized or any(path.endswith(p) or p.endswith(path) for p in normalized):
            hit["score"] = score + boost
            channels = set(hit.get("match_channels") or [])
            channels.add("hierarchy")
            hit["match_channels"] = sorted(channels)
        boosted.append(hit)
    boosted.sort(key=lambda r: float(r.get("score") or 0.0), reverse=True)
    return boosted


def expand_graph_neighbors(
    seed_rows: list[dict[str, Any]],
    *,
    neighbor_map: dict[str, list[dict[str, Any]]],
    weight: float = 0.5,
    k: int = 60,
) -> list[dict[str, Any]]:
    """Build a graph channel from 1-hop neighbors of top seed hits."""
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for rank, seed in enumerate(seed_rows[:8], start=1):
        sid = seed.get("symbol_id")
        if not sid:
            continue
        for nbr in neighbor_map.get(sid, []):
            nid = nbr.get("symbol_id")
            if not nid or nid in seen or nid == sid:
                continue
            seen.add(nid)
            row = dict(nbr)
            row["score"] = weight * (1.0 / (k + rank))
            out.append(row)
    return out


def feature_rerank(
    rows: list[dict[str, Any]],
    *,
    query: str,
    classification: QueryClassification,
) -> list[dict[str, Any]]:
    """Cheap feature reranker on fused shortlist (no cross-encoder dependency)."""
    tokens = [t.lower() for t in re.findall(r"[A-Za-z0-9_.]+", query) if len(t) > 1]
    token_set = set(tokens)
    ident_set = {i.lower() for i in classification.identifiers}
    path_needles = [p.lower().replace("\\", "/") for p in classification.paths]

    reranked: list[dict[str, Any]] = []
    for row in rows:
        score = float(row.get("score") or 0.0)
        qname = (row.get("qualified_name") or "").lower()
        name = (row.get("name") or qname.split(".")[-1]).lower()
        path = (row.get("file_path") or "").replace("\\", "/").lower()
        summary = (row.get("summary") or "").lower()
        signature = (row.get("signature") or "").lower()
        file_class = (row.get("file_class") or row.get("domain") or "").lower()

        overlap = 0.0
        for tok in token_set:
            if tok in qname or tok in name or tok in path:
                overlap += 1.0
            elif tok in summary or tok in signature:
                overlap += 0.35
        if token_set:
            overlap /= max(1, len(token_set))

        exact_ident = 0.0
        for ident in ident_set:
            if ident == name or ident == qname or qname.endswith("." + ident):
                exact_ident = 1.0
                break
            if ident in qname:
                exact_ident = max(exact_ident, 0.6)

        path_boost = 0.0
        for needle in path_needles:
            if needle and (needle in path or path.endswith(needle) or needle.endswith(path)):
                path_boost = 1.0
                break

        diversify_penalty = 0.0
        if classification.query_class != QueryClass.STACK_TRACE:
            if file_class in {"vendor", "generated"}:
                diversify_penalty = 0.25
            elif file_class == "test" and classification.query_class not in {
                QueryClass.FEATURE,
                QueryClass.GENERAL,
            }:
                diversify_penalty = 0.08

        channel_bonus = 0.04 * len(row.get("match_channels") or [])
        adjusted = (
            score
            + 0.35 * overlap
            + 0.45 * exact_ident
            + 0.4 * path_boost
            + channel_bonus
            - diversify_penalty
        )
        hit = dict(row)
        hit["score"] = adjusted
        hit["rerank_features"] = {
            "overlap": round(overlap, 3),
            "exact_ident": exact_ident,
            "path_boost": path_boost,
        }
        reranked.append(hit)

    reranked.sort(key=lambda r: float(r.get("score") or 0.0), reverse=True)
    return reranked


def diversify_hits(
    rows: list[dict[str, Any]],
    *,
    limit: int,
    max_per_file: int = 3,
    lambda_mmr: float = 0.7,
) -> list[dict[str, Any]]:
    """MMR-ish diversity with a hard per-file cap."""
    if not rows:
        return []
    selected: list[dict[str, Any]] = []
    per_file: dict[str, int] = {}

    def _sim(a: dict[str, Any], b: dict[str, Any]) -> float:
        pa = (a.get("file_path") or "").lower()
        pb = (b.get("file_path") or "").lower()
        if pa and pa == pb:
            return 0.85
        qa = (a.get("qualified_name") or "").lower()
        qb = (b.get("qualified_name") or "").lower()
        if qa and qb and (qa in qb or qb in qa):
            return 0.5
        return 0.0

    candidates = list(rows)
    while candidates and len(selected) < limit:
        best_idx = 0
        best_score = -math.inf
        for idx, cand in enumerate(candidates):
            path = cand.get("file_path") or ""
            if per_file.get(path, 0) >= max_per_file:
                continue
            relevance = float(cand.get("score") or 0.0)
            diversity = 0.0
            if selected:
                diversity = max(_sim(cand, s) for s in selected)
            mmr = lambda_mmr * relevance - (1.0 - lambda_mmr) * diversity
            if mmr > best_score:
                best_score = mmr
                best_idx = idx
        if best_score == -math.inf:
            break
        chosen = candidates.pop(best_idx)
        selected.append(chosen)
        path = chosen.get("file_path") or ""
        per_file[path] = per_file.get(path, 0) + 1
    return selected

