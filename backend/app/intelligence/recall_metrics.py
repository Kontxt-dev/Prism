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
