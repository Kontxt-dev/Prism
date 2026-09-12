"""Multi-channel retrieval fusion, hierarchy, rerank, and diversity."""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Any

from app.intelligence.query_classify import QueryClass, QueryClassification
from app.intelligence.query_literals import extract_query_literals


def candidate_key(row: dict[str, Any], index: int | None = None) -> str:
    """Stable identity for a retrieval hit across rerank round-trips.

    ``index`` must be supplied consistently by every caller in the same
    round-trip; rows with no hit_id/symbol_id/chunk_id would otherwise collapse
    onto one key and be deduplicated away.
    """
    ident = row.get("hit_id") or row.get("symbol_id") or row.get("chunk_id")
    if ident:
        return str(ident)
    return f"__idx__{index}" if index is not None else f"__obj__{id(row)}"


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
    channel_contrib: dict[str, dict[str, float]] = {}
    channel_ranks: dict[str, dict[str, int]] = {}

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
            channel_contrib.setdefault(sid, {})[channel] = (
                channel_contrib.get(sid, {}).get(channel, 0.0) + contrib
            )
            channel_ranks.setdefault(sid, {})[channel] = rank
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
    for sid, score in ordered[: max(limit, limit * 3)]:
        row = meta.get(sid)
        if not row:
            continue
        hit = dict(row)
        hit["score"] = score
        hit["match_channels"] = sorted(sources.get(sid, set()))
        hit["channel_scores"] = {
            ch: round(v, 6) for ch, v in (channel_contrib.get(sid) or {}).items()
        }
        hit["channel_ranks"] = dict(channel_ranks.get(sid) or {})
        out.append(hit)
    return out


def adaptive_channel_weights(
    query: str,
    base_weights: dict[str, float],
    corpus_idf: dict[str, float] | None,
    *,
    high_idf: float = 3.0,
    low_idf: float = 2.0,
) -> dict[str, float]:
    """Query-adaptive RRF multipliers: sparse for rare terms, dense for common."""
    from app.intelligence.idf_stats import idf_weight

    tokens = [
        t.lower()
        for t in re.findall(r"[A-Za-z_][A-Za-z0-9_]+", query or "")
        if len(t) > 1
    ]
    if not tokens:
        return dict(base_weights)

    mean_idf = sum(idf_weight(t, corpus_idf, n_docs_fallback=100) for t in tokens) / len(
        tokens
    )

    if mean_idf > high_idf:
        multipliers = {
            "exact": 1.25,
            "exact_code": 1.3,
            "zoekt": 1.25,
            "sparse": 1.2,
            "bm25": 1.2,
            "lexical": 1.1,
            "dense": 0.92,
            "graph": 1.0,
            "map": 0.95,
            "path": 1.05,
        }
    elif mean_idf < low_idf:
        multipliers = {
            "exact": 1.05,
            "exact_code": 0.95,
            "zoekt": 0.95,
            "sparse": 0.92,
            "bm25": 0.92,
            "lexical": 0.95,
            "dense": 1.2,
            "graph": 1.05,
            "map": 1.15,
            "path": 1.0,
        }
    else:
        multipliers = {
            "exact": 1.1,
            "exact_code": 1.05,
            "zoekt": 1.05,
            "sparse": 1.0,
            "bm25": 1.0,
            "lexical": 1.0,
            "dense": 1.0,
            "graph": 1.0,
            "map": 1.05,
            "path": 1.0,
        }

    out: dict[str, float] = {}
    for channel, weight in base_weights.items():
        out[channel] = float(weight) * multipliers.get(channel, 1.0)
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


def _corpus_df(rows: list[dict[str, Any]], tokens: list[str]) -> dict[str, int]:
    df: Counter[str] = Counter()
    for row in rows:
        blob = " ".join(
            str(row.get(k) or "")
            for k in (
                "qualified_name",
                "name",
                "file_path",
                "signature",
                "summary",
                "chunk_text",
                "body_snippet",
            )
        ).lower()
        for tok in tokens:
            if tok in blob:
                df[tok] += 1
    return dict(df)


_ENTRYPOINT_STEMS = frozenset(
    {
        "main",
        "__main__",
        "app",
        "server",
        "cli",
        "wsgi",
        "asgi",
        "manage",
        "program",
        "application",
        "bootstrap",
        "entrypoint",
        "routes",
        "router",
        "routing",
        "urls",
    }
)

_WEAK_ENTRYPOINT_STEMS = frozenset({"index"})

_ENTRYPOINT_SUFFIXES = (
    ".py",
    ".ts",
    ".tsx",
    ".js",
    ".jsx",
    ".mjs",
    ".cjs",
    ".mts",
    ".cts",
    ".go",
    ".rs",
    ".java",
    ".rb",
    ".php",
    ".c",
    ".cc",
    ".cpp",
    ".cs",
    ".kt",
    ".scala",
    ".vue",
    ".svelte",
)

_ENTRYPOINT_QUERY_CLASSES = frozenset(
    {"behavioral", "multi_hop", "feature", "architecture", "general"}
)

_NON_ENTRYPOINT_SEGMENTS = frozenset(
    {
        "example",
        "examples",
        "demo",
        "demos",
        "sample",
        "samples",
        "fixture",
        "fixtures",
        "testdata",
        "vendor",
        "node_modules",
        "third_party",
    }
)


def _entrypoint_score(path: str) -> float:
    """Rank wiring files by name: cheap to find structurally, invisible to similarity."""
    normalized = (path or "").replace("\\", "/").lower()
    if not normalized.endswith(_ENTRYPOINT_SUFFIXES):
        return 0.0
    segments = normalized.split("/")
    if set(segments[:-1]) & _NON_ENTRYPOINT_SEGMENTS:
        return 0.0
    stem = segments[-1].rsplit(".", 1)[0]
    if stem in _ENTRYPOINT_STEMS:
        return 1.0
    if stem in _WEAK_ENTRYPOINT_STEMS:
        return 0.6
    return 0.0


def _role_features(path: str, kind: str, name: str, query_idents: set[str]) -> dict[str, float]:
    p = path.lower()
    k = (kind or "").lower()
    is_test = "/test" in p or p.startswith("test") or "/tests/" in p or name.startswith("test_")
    is_example = (
        "/example" in p
        or "/demo/" in p
        or "/demos/" in p
        or p.startswith("demo/")
        or p.startswith("demos/")
        or "/samples/" in p
    )
    is_landing = any(
        x in p
        for x in (
            "/landing/",
            "/marketing/",
            "/website/",
            "/apps/admin",
            "next.config",
        )
    )
    is_impl = any(
        x in p
        for x in ("/src/", "/lib/", "/packages/", "/backend/", "/core/", "/runtime/")
    ) and not is_test and not is_example and not is_landing
    is_definition = k in {"function", "method", "class", "constant", "interface"} and not is_test
    name_only_usage = 0.0
    if name and name.lower() in query_idents and (is_test or is_example or is_landing):
        name_only_usage = 1.0
    is_entrypoint = 0.0
    if not is_test and not is_example and not is_landing:
        is_entrypoint = _entrypoint_score(p)
    return {
        "is_test": 1.0 if is_test else 0.0,
        "is_example": 1.0 if is_example else 0.0,
        "is_landing": 1.0 if is_landing else 0.0,
        "is_impl": 1.0 if is_impl else 0.0,
        "is_definition": 1.0 if is_definition else 0.0,
        "is_constant": 1.0 if k == "constant" else 0.0,
        "is_entrypoint": is_entrypoint,
        "name_only_usage": name_only_usage,
    }


def _code_role_boost(
    name: str,
    kind: str,
    file_path: str,
    *,
    query_class: str,
) -> float:
    """Boost shared activities/workflows; demote generic worker runners."""
    if query_class not in {
        "behavioral",
        "multi_hop",
        "feature",
        "architecture",
        "general",
    }:
        return 0.0

    p = (file_path or "").replace("\\", "/").lower()
    n = (name or "").lower()
    k = (kind or "").lower()

    boost = 0.0
    if any(x in p for x in ("/shared/", "shared_activities", "/workflows/", "/activities/")):
        if k in {"function", "method", "class", "activity"} and not n.startswith("run_"):
            boost += 0.22
    if n.endswith("_activity") or n.endswith("_workflow"):
        boost += 0.12
    if n.startswith("run_") or "worker" in n or "runner" in n:
        if "/worker" in p or "/runners/" in p or n.startswith("run_"):
            boost -= 0.15
    return boost


def feature_rerank(
    rows: list[dict[str, Any]],
    *,
    query: str,
    classification: QueryClassification,
    corpus_idf: dict[str, float] | None = None,
) -> list[dict[str, Any]]:
    """Feature reranker with IDF, definition-vs-usage, and literal co-occurrence."""
    tokens = [t.lower() for t in re.findall(r"[A-Za-z0-9_.:/-]+", query) if len(t) > 1]
    token_set = set(tokens)
    ident_set = {i.lower() for i in classification.identifiers}
    path_needles = [p.lower().replace("\\", "/") for p in classification.paths]
    literals = extract_query_literals(query)
    pin_terms = [t.lower() for t in literals.pin_terms()]
    n_docs = max(1, len(rows))
    df = _corpus_df(rows, tokens) if not corpus_idf else {}

    reranked: list[dict[str, Any]] = []
    for row in rows:
        score = float(row.get("score") or 0.0)
        qname = (row.get("qualified_name") or "").lower()
        name = (row.get("name") or qname.split(".")[-1]).lower()
        path = (row.get("file_path") or "").replace("\\", "/").lower()
        summary = (row.get("summary") or "").lower()
        signature = (row.get("signature") or "").lower()
        body = (row.get("chunk_text") or row.get("body_snippet") or "").lower()
        kind = (row.get("kind") or "").lower()
        file_class = (row.get("file_class") or row.get("domain") or "").lower()
        blob = " ".join([qname, name, path, summary, signature, body])

        # IDF-weighted token overlap (prefer corpus IDF when available)
        overlap = 0.0
        weight_sum = 0.0
        for tok in token_set:
            if corpus_idf and tok in corpus_idf:
                idf = float(corpus_idf[tok])
            else:
                idf = math.log(1.0 + n_docs / (1.0 + df.get(tok, 0)))
            weight_sum += idf
            if tok in qname or tok in name or tok in path:
                overlap += idf
            elif tok in body:
                overlap += 0.7 * idf
            elif tok in summary or tok in signature:
                overlap += 0.35 * idf
        if weight_sum:
            overlap /= weight_sum

        exact_ident = 0.0
        for ident in ident_set:
            if ident == name or ident == qname or qname.endswith("." + ident):
                exact_ident = 1.0
                break
            if ident in qname:
                exact_ident = max(exact_ident, 0.6)

        # Literal co-occurrence: both send_email and email:send in same body.
        literal_hits = sum(1 for t in pin_terms if t in blob)
        literal_cooccur = 0.0
        if len(pin_terms) >= 2 and literal_hits >= 2:
            literal_cooccur = 1.0
        elif literal_hits >= 1:
            literal_cooccur = 0.45

        path_boost = 0.0
        for needle in path_needles:
            if needle and (needle in path or path.endswith(needle) or needle.endswith(path)):
                path_boost = 1.0
                break

        roles = _role_features(path, kind, name, ident_set)

        diversify_penalty = 0.0
        if classification.query_class != QueryClass.STACK_TRACE:
            if file_class in {"vendor", "generated"}:
                diversify_penalty = 0.25
            elif file_class == "test" and classification.query_class not in {
                QueryClass.FEATURE,
                QueryClass.GENERAL,
            }:
                diversify_penalty = 0.08

        doc_penalty = 0.0
        ql = (query or "").lower()
        docs_intent = any(
            x in ql
            for x in (
                " vs ",
                "versus",
                "compare",
                "difference between",
                "when to use",
                "readme",
            )
        )
        if classification.query_class in {
            QueryClass.ARCHITECTURE,
            QueryClass.FEATURE,
            QueryClass.GENERAL,
            QueryClass.IDENTIFIER,
        }:
            doc_needles = (
                "/landing/",
                "/docs/",
                "/marketing/",
                "/website/",
                "/content/",
                "/demo/",
                "/demos/",
                "/apps/admin",
                "next.config",
                "readme",
                "testing_guide",
                "api-reference",
                "api_reference",
                "/guides/",
                ".md",
            )
            if any(n in path for n in doc_needles) or roles.get("is_landing"):
                # Harder demotion so docs/landing cannot outrank implementation.
                from app.config import settings as _settings

                doc_penalty = float(getattr(_settings, "retrieval_doc_demotion", 0.55))
                # Landing / marketing frontend is almost never the answer for code questions.
                if roles.get("is_landing") or "/landing/" in path or "next.config" in path:
                    doc_penalty = max(doc_penalty, 0.85)
                if "/demos/" in path or "/demo/" in path:
                    doc_penalty = max(doc_penalty, 0.65)
                    # Implementation questions about webhooks/endpoints should almost
                    # never surface demo/policy playgrounds as primary evidence.
                    if any(
                        needle in ql
                        for needle in (
                            "webhook",
                            "endpoint",
                            "api route",
                            "handler",
                            "implement",
                        )
                    ):
                        doc_penalty = max(doc_penalty, 0.9)
                # Extra penalty when the hit is markdown/docs without an impl kind.
                if path.endswith(".md") or "/docs/" in path:
                    doc_penalty = max(doc_penalty, 0.7)
                    # Comparison / intent questions may need README claims.
                    if docs_intent and "readme" in path:
                        doc_penalty *= 0.25
                if kind in {"function", "method", "class", "constant"} and "/docs/" not in path:
                    if not roles.get("is_landing"):
                        doc_penalty *= 0.4

        # Soften exact-name domination for examples/tests that share the query identifier.
        exact_weight = 0.28 if roles["name_only_usage"] else 0.38
        role_boost = (
            0.22 * roles["is_definition"]
            + 0.18 * roles["is_constant"]
            + 0.12 * roles["is_impl"]
            - 0.18 * roles["is_example"]
            - 0.22 * roles.get("is_landing", 0.0)
            - 0.10 * roles["is_test"]
            - 0.25 * roles["name_only_usage"]
        )
        entrypoint_boost = 0.0
        has_literals = bool(pin_terms or ident_set)
        if (
            classification.query_class.value in _ENTRYPOINT_QUERY_CLASSES
            and not has_literals
        ):
            entrypoint_boost = 0.20 * roles.get("is_entrypoint", 0.0)
        role_boost += entrypoint_boost

        code_role = _code_role_boost(
            name,
            kind,
            path,
            query_class=classification.query_class.value,
        )
        role_boost += code_role

        pin_bonus = 0.35 if "literal_pin" in (row.get("match_channels") or []) else 0.0
        channel_bonus = 0.03 * len(row.get("match_channels") or [])
        adjusted = (
            score
            + 0.40 * overlap
            + exact_weight * exact_ident
            + 0.35 * path_boost
            + 0.55 * literal_cooccur
            + role_boost
            + pin_bonus
            + channel_bonus
            - diversify_penalty
            - doc_penalty
        )
        hit = dict(row)
        hit["score"] = adjusted
        hit["rerank_features"] = {
            "overlap": round(overlap, 3),
            "exact_ident": exact_ident,
            "path_boost": path_boost,
            "literal_cooccur": literal_cooccur,
            "role_boost": round(role_boost, 3),
            "code_role_boost": round(code_role, 3),
            "entrypoint_boost": round(entrypoint_boost, 3),
            **{k: v for k, v in roles.items()},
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
    reserved_pins: int = 0,
) -> list[dict[str, Any]]:
    """MMR-ish diversity with a hard per-file cap; preserve literal pins."""
    if not rows:
        return []

    pins = [r for r in rows if "literal_pin" in (r.get("match_channels") or [])]
    pin_budget = min(len(pins), max(0, reserved_pins))
    selected: list[dict[str, Any]] = []
    selected_keys: set[str] = set()
    per_file: dict[str, int] = {}

    def _key(row: dict[str, Any]) -> str:
        return str(row.get("hit_id") or row.get("symbol_id") or row.get("chunk_id") or id(row))

    for pin in pins[:pin_budget]:
        key = _key(pin)
        if key in selected_keys:
            continue
        selected.append(pin)
        selected_keys.add(key)
        path = pin.get("file_path") or ""
        per_file[path] = per_file.get(path, 0) + 1
        if len(selected) >= limit:
            return selected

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

    candidates = [r for r in rows if _key(r) not in selected_keys]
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
        selected_keys.add(_key(chosen))
        path = chosen.get("file_path") or ""
        per_file[path] = per_file.get(path, 0) + 1
    return selected


def preserve_and_merge_pins(
    ranked: list[dict[str, Any]],
    pins: list[dict[str, Any]],
    *,
    limit: int,
    pin_slots: int,
) -> list[dict[str, Any]]:
    """Ensure pinned literal hits occupy reserved slots in the final shortlist."""
    if not pins:
        return ranked[:limit]
    out: list[dict[str, Any]] = []
    seen: set[str] = set()

    def _key(row: dict[str, Any]) -> str:
        return str(row.get("hit_id") or row.get("symbol_id") or row.get("chunk_id") or id(row))

    for pin in pins[:pin_slots]:
        key = _key(pin)
        if key in seen:
            continue
        hit = dict(pin)
        channels = set(hit.get("match_channels") or [])
        channels.add("literal_pin")
        hit["match_channels"] = sorted(channels)
        out.append(hit)
        seen.add(key)
    for row in ranked:
        key = _key(row)
        if key in seen:
            continue
        out.append(row)
        seen.add(key)
        if len(out) >= limit:
            break
    return out[:limit]
