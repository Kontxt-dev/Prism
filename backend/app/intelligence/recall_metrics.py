"""Precision/recall metrics for codebase search quality benchmarks."""

from __future__ import annotations


def _normalize_hits(hits: list[str]) -> list[str]:
    return [h.strip().lower() for h in hits if h and h.strip()]


def precision_at_k(retrieved: list[str], expected: list[str], k: int) -> float:
    """Fraction of top-k retrieved hits that are relevant."""
    if k <= 0:
        return 0.0
    top = _normalize_hits(retrieved[:k])
    if not top:
        return 0.0
    expected_set = set(_normalize_hits(expected))
    relevant = sum(1 for hit in top if _hit_matches(hit, expected_set))
    return relevant / len(top)


def recall_at_k(retrieved: list[str], expected: list[str], k: int) -> float:
    """Fraction of expected targets found in top-k retrieved hits."""
    if not expected:
        return 1.0
    top = _normalize_hits(retrieved[:k])
    expected_norm = _normalize_hits(expected)
    if not expected_norm:
        return 1.0
    found = sum(1 for exp in expected_norm if any(_hit_matches(hit, {exp}) for hit in top))
    return found / len(expected_norm)


def mean_reciprocal_rank(retrieved: list[str], expected: list[str]) -> float:
    """Reciprocal rank of the first relevant hit (0 if none)."""
    expected_set = set(_normalize_hits(expected))
    for rank, hit in enumerate(_normalize_hits(retrieved), start=1):
        if _hit_matches(hit, expected_set):
            return 1.0 / rank
    return 0.0


def ndcg_at_k(retrieved: list[str], expected: list[str], k: int) -> float:
    """Normalized Discounted Cumulative Gain at k (binary relevance)."""
    import math

    if k <= 0:
        return 0.0
    expected_norm = _normalize_hits(expected)
    if not expected_norm:
        return 1.0
    remaining = set(expected_norm)
    top = _normalize_hits(retrieved[:k])
    dcg = 0.0
    for i, hit in enumerate(top, start=1):
        matched = None
        for exp in list(remaining):
            if _hit_matches(hit, {exp}):
                matched = exp
                break
        if matched is None:
            continue
        remaining.discard(matched)
        dcg += 1.0 / math.log2(i + 1)
    ideal_rels = min(k, len(expected_norm))
    idcg = sum(1.0 / math.log2(i + 1) for i in range(1, ideal_rels + 1))
    if idcg <= 0:
        return 0.0
    return min(1.0, dcg / idcg)


def exclusion_respect_rate(
    retrieved_paths: list[str],
    excluded_terms: list[str],
    *,
    k: int = 5,
) -> float:
    """1.0 if none of the top-k paths contain excluded terms; else 0.0."""
    if not excluded_terms:
        return 1.0
    top = _normalize_hits(retrieved_paths[:k])
    excl = [e.strip().lower() for e in excluded_terms if e and e.strip()]
    if not excl:
        return 1.0
    for path in top:
        for term in excl:
            if term in path:
                return 0.0
    return 1.0


def _hit_matches(hit: str, expected_set: set[str]) -> bool:
    for exp in expected_set:
        if hit == exp or hit.endswith(f".{exp}") or exp.endswith(f".{hit}"):
            return True
        if "." in hit and hit.rsplit(".", 1)[0] == exp:
            return True
        # Path-style: basename / suffix match
        if "/" in hit or "/" in exp:
            hit_norm = hit.replace("\\", "/")
            exp_norm = exp.replace("\\", "/")
            if hit_norm == exp_norm:
                return True
            if hit_norm.endswith("/" + exp_norm) or exp_norm.endswith("/" + hit_norm):
                return True
            if hit_norm.rsplit("/", 1)[-1] == exp_norm.rsplit("/", 1)[-1]:
                return True
    return False
