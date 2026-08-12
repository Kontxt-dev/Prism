"""Cheap cross-encoder-style feature rerank boost for top candidates.

Deterministic lexical interaction over query↔passage pairs (no GPU model).
Applied after feature_rerank on the shortlist; OpenRouter listwise may refine further.
"""

from __future__ import annotations

import re
from typing import Any

from app.intelligence.query_literals import extract_query_literals


def cross_encode_rerank(
    rows: list[dict[str, Any]],
    *,
    query: str,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    """Score query-document token interactions and reorder."""
    if not rows:
        return []
    q_tokens = [t.lower() for t in re.findall(r"[A-Za-z0-9_.:/-]+", query or "") if len(t) > 1]
    if not q_tokens:
        return rows[:limit] if limit else rows

    literals = extract_query_literals(query)
    pin_terms = [t.lower() for t in literals.pin_terms()]
    q_set = set(q_tokens)
    scored: list[dict[str, Any]] = []
    for row in rows:
        base = float(row.get("score") or 0.0)
        name = str(row.get("name") or row.get("qualified_name") or "")
        path = str(row.get("file_path") or "")
        sig = str(row.get("signature") or "")
        body = str(row.get("chunk_text") or row.get("body_snippet") or "")[:1200]
        blob = " ".join(x for x in (name, path, sig, row.get("summary"), body) if x).lower()
        d_tokens = set(re.findall(r"[A-Za-z0-9_.:/-]+", blob))
        if not d_tokens:
            hit = dict(row)
            hit["ce_score"] = base
            scored.append(hit)
            continue
        inter = len(q_set & d_tokens)
        union = len(q_set | d_tokens) or 1
        jaccard = inter / union
        density = inter / max(1, len(q_set))
        # Entity interactions: query identifiers appearing in body/signature/path.
        entity_hits = 0.0
        for term in pin_terms:
            if term and term in blob:
                entity_hits += 1.0
        entity_score = entity_hits / max(1, len(pin_terms)) if pin_terms else 0.0
        path_affinity = 0.0
        for term in pin_terms:
            if term and term in path.lower():
                path_affinity = 1.0
                break
        kind = (row.get("kind") or "").lower()
        kind_bonus = 0.08 if kind in {"constant", "function", "method", "class"} else 0.0
        ce = base + 0.22 * jaccard + 0.18 * density + 0.35 * entity_score + 0.1 * path_affinity + kind_bonus
        hit = dict(row)
        hit["score"] = ce
        hit["ce_score"] = round(ce, 4)
        hit["ce_features"] = {
            "jaccard": round(jaccard, 3),
            "density": round(density, 3),
            "entity_score": round(entity_score, 3),
        }
        scored.append(hit)

    scored.sort(key=lambda r: float(r.get("score") or 0.0), reverse=True)
    return scored[:limit] if limit else scored
