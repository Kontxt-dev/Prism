"""RepoCoder-style iterative second-pass retrieval expansion."""

from __future__ import annotations

from typing import Any


def should_iterate(
    hits: list[dict[str, Any]],
    *,
    min_hits: int = 3,
    min_best_score: float = 0.08,
    require_symbol_diversity: int = 2,
) -> bool:
    """Return True when first-pass evidence coverage looks weak."""
    if len(hits) < min_hits:
        return True
    best = max((float(h.get("score") or 0.0) for h in hits), default=0.0)
    if best < min_best_score:
        return True
    symbols = {h.get("symbol_id") for h in hits if h.get("symbol_id")}
    paths = {h.get("file_path") for h in hits if h.get("file_path")}
    if len(symbols) < require_symbol_diversity and len(paths) < require_symbol_diversity:
        return True
    return False


def build_expansion_queries(
    hits: list[dict[str, Any]],
    *,
    original_query: str,
    limit: int = 4,
) -> list[str]:
    """Build focused follow-up queries from discovered symbols and files."""
    queries: list[str] = []
    seen: set[str] = set()

    def _add(q: str) -> None:
        cleaned = " ".join(q.split()).strip()
        key = cleaned.lower()
        if not cleaned or key in seen or key == original_query.strip().lower():
            return
        seen.add(key)
        queries.append(cleaned)

    for hit in hits[:12]:
        qname = hit.get("qualified_name")
        if qname:
            _add(str(qname))
        path = hit.get("file_path")
        if path:
            _add(str(path))
        preview = hit.get("chunk_text") or hit.get("signature")
        if preview:
            # Keep short distinctive phrases from the passage.
            tokens = [t for t in str(preview).replace("\n", " ").split() if len(t) > 3][:6]
            if tokens:
                _add(" ".join(tokens))
        if len(queries) >= limit:
            break
    return queries[:limit]


def merge_iterative_hits(
    primary: list[dict[str, Any]],
    secondary: list[dict[str, Any]],
    *,
    limit: int,
    secondary_boost: float = 0.85,
) -> list[dict[str, Any]]:
    """Merge second-pass hits without discarding first-pass ranking dominance."""
    scores: dict[str, float] = {}
    meta: dict[str, dict[str, Any]] = {}

    def _key(row: dict[str, Any]) -> str | None:
        return row.get("hit_id") or row.get("symbol_id") or row.get("chunk_id")

    for rank, row in enumerate(primary, start=1):
        key = _key(row)
        if not key:
            continue
        scores[key] = float(row.get("score") or 0.0) + (1.0 / (60 + rank))
        meta[key] = dict(row)

    for rank, row in enumerate(secondary, start=1):
        key = _key(row)
        if not key:
            continue
        contrib = secondary_boost * (1.0 / (60 + rank))
        scores[key] = scores.get(key, 0.0) + contrib
        if key not in meta:
            meta[key] = dict(row)
            channels = set(meta[key].get("match_channels") or [])
            channels.add("iterative")
            meta[key]["match_channels"] = sorted(channels)
        else:
            channels = set(meta[key].get("match_channels") or [])
            channels.add("iterative")
            meta[key]["match_channels"] = sorted(channels)

    ordered = sorted(scores.items(), key=lambda item: item[1], reverse=True)
    out: list[dict[str, Any]] = []
    for key, score in ordered[:limit]:
        row = dict(meta[key])
        row["score"] = score
        out.append(row)
    return out
