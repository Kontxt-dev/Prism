"""Confidence scoring for assembled evidence packs."""

from __future__ import annotations

from typing import Any


_RELEVANCE_FLOOR = 0.35
_RELEVANCE_GOOD = 0.50

_DOC_HINTS = (
    "/landing/",
    "/docs/",
    "/marketing/",
    "/demo/",
    "/demos/",
    "/website/",
    "/content/",
    "/apps/admin",
    "readme",
    "next.config",
)


def score_pack_confidence(
    hits: list[dict[str, Any]],
    *,
    pack: dict[str, Any] | None = None,
    query: str | None = None,
    answerability: dict[str, Any] | None = None,
    scaffold_mode: bool = False,
    hop_pending: list[str] | None = None,
    owner_only_read: bool = False,
) -> tuple[float, list[str]]:
    """Return (confidence 0..1, warning list) for a retrieval pack.

    Hop-complete: confidence tracks grounded_obligations / required hops.
    Missing required hops => hard fail-loud cap (never 1.00).
    """
    warnings: list[str] = []
    if not hits:
        return 0.05, ["No retrieval hits; do not invent implementation details"]

    best = max((float(h.get("score") or 0.0) for h in hits), default=0.0)
    primary = (pack or {}).get("primary_evidence") or []
    definitions = (pack or {}).get("definitions") or []
    coverage = (pack or {}).get("coverage") or {}
    with_code = sum(1 for p in primary if p.get("chunk_text"))
    multi_channel = sum(1 for h in hits[:8] if len(h.get("match_channels") or []) >= 2)
    files = {(h.get("file_path") or "").replace("\\", "/").lower() for h in hits[:12]}
    files.discard("")
    impl_hits = sum(
        1
        for h in hits[:12]
        if (h.get("file_class") or "").lower() == "production"
        or (h.get("kind") or "").lower() in {"function", "method", "class"}
    )
    doc_hits = sum(1 for f in files if any(x in f for x in _DOC_HINTS))

    test_like = 0
    def_like = 0
    for h in list(hits[:12]) + definitions:
        path = (h.get("file_path") or "").lower()
        kind = (h.get("kind") or "").lower()
        if "/test" in path or "/example" in path or "/demo" in path or "/demos/" in path:
            test_like += 1
        elif kind in {"function", "method", "class", "constant"} or "definition" in (
            h.get("match_channels") or []
        ):
            def_like += 1

    grounded = list(coverage.get("grounded_entities") or [])
    uncovered = list(coverage.get("uncovered_entities") or [])
    if answerability:
        grounded = list(answerability.get("grounded_entities") or grounded)
        uncovered = list(answerability.get("missing_entities") or uncovered)

    # Query-conditioned entity coverage when query provided.
    if query and not grounded and not uncovered:
        from app.intelligence.query_literals import extract_query_literals

        terms = extract_query_literals(query).pin_terms(limit=10)
        from app.intelligence.subject_grounding import hit_text_blob

        blob = "\n".join(
            hit_text_blob(x)
            for x in (primary + definitions + hits[:12])
        ).lower()
        for term in terms:
            if term.lower() in blob:
                grounded.append(term)
            else:
                uncovered.append(term)

    confidence = 0.15
    if best >= 0.08:
        confidence += 0.12
    if best >= 0.15:
        confidence += 0.08
    if with_code >= 2:
        confidence += 0.12
    elif with_code >= 1:
        confidence += 0.06
    else:
        warnings.append("Little or no source code in evidence; avoid guessing internals")
    if multi_channel >= 2:
        confidence += 0.08
    if len(files) >= 2:
        confidence += 0.06
    if impl_hits >= 1:
        confidence += 0.08
    if def_like >= 1:
        confidence += 0.12
    if definitions:
        confidence += 0.06
    if doc_hits >= 2 and impl_hits == 0 and not scaffold_mode:
        confidence -= 0.2
        warnings.append("Evidence skewed toward docs/landing; prefer implementation files")
    if test_like >= 3 and def_like == 0:
        confidence -= 0.25
        warnings.append("Evidence skewed toward tests/examples without implementation definitions")

    entity_total = len(grounded) + len(uncovered)
    if entity_total and not scaffold_mode:
        coverage_ratio = len(grounded) / entity_total
        confidence += 0.20 * coverage_ratio
        if uncovered:
            confidence -= min(0.35, 0.12 * len(uncovered))
            warnings.append("Missing evidence for: " + ", ".join(uncovered[:6]))

    uncovered_obls: list[Any] = []
    grounded_obls: list[Any] = []
    if not scaffold_mode:
        # Per-obligation checklist: hop-complete scoring.
        uncovered_obls = list((answerability or {}).get("uncovered_obligations") or [])
        grounded_obls = list((answerability or {}).get("grounded_obligations") or [])
        if not uncovered_obls and pack:
            uncovered_obls = list((pack.get("coverage") or {}).get("uncovered_obligations") or [])
            grounded_obls = list((pack.get("coverage") or {}).get("grounded_obligations") or [])

        hop_total = int((answerability or {}).get("hop_total") or 0)
        hop_grounded = int((answerability or {}).get("hop_grounded") or 0)
        if not hop_total and (grounded_obls or uncovered_obls):
            hop_total = len(grounded_obls) + len(uncovered_obls)
            hop_grounded = len(grounded_obls)
        hop_ratio = (hop_grounded / hop_total) if hop_total else None

        if hop_ratio is not None:
            # Blend shape score with hop completeness — never claim 1.0 with missing hops.
            confidence = 0.35 * confidence + 0.65 * (0.15 + 0.85 * hop_ratio)
            if hop_ratio < 1.0:
                confidence = min(confidence, 0.42)
                labels = [
                    (u.get("id") if isinstance(u, dict) else str(u)) for u in uncovered_obls[:6]
                ]
                warnings.append("Uncovered obligations: " + ", ".join(str(x) for x in labels if x))
            elif answerability and answerability.get("answerable") is True:
                if not (hop_pending or owner_only_read):
                    confidence = max(confidence, 0.72)
                    if impl_hits > 0:  # body-level implementation confirmed, not identity-only
                        confidence += 0.08
        elif uncovered_obls:
            confidence = min(confidence, 0.42)
            labels = [
                (u.get("id") if isinstance(u, dict) else str(u)) for u in uncovered_obls[:6]
            ]
            warnings.append("Uncovered obligations: " + ", ".join(str(x) for x in labels if x))
        elif grounded_obls and answerability and answerability.get("answerable") is True:
            confidence += 0.06

        if answerability and answerability.get("answerable") is False:
            confidence = min(confidence, 0.42)
            reason = answerability.get("reason") or "answerability_failed"
            warnings.append(f"Answerability check failed ({reason})")
        elif answerability and answerability.get("answerable") is True and hop_ratio is None:
            confidence += 0.08

        # Hard cap when required entities/hops remain uncovered.
        if uncovered or uncovered_obls:
            confidence = min(confidence, 0.55 if (grounded or grounded_obls) else 0.35)
        if uncovered_obls:
            confidence = min(confidence, 0.42)

    # Reranker relevance is the only signal that reflects whether the evidence
    # actually matches the question rather than merely looking like code. It
    # matters most when no mandatory hop was proven, where every other term
    # above measures shape alone and a pile of unrelated files can reach 1.0.
    # A manifest was addressed by name, not matched by similarity, so it is
    # authoritative for the question that pulled it in. Reranker relevance
    # scores it poorly -- a dependency list reads nothing like the sentence
    # asking about it -- so relevance must not veto it.
    has_manifest = any("manifest" in (p.get("match_channels") or []) for p in primary)
    rerank_scores = [
        float(h["rerank_score"]) for h in hits[:12] if h.get("rerank_score") is not None
    ]
    if rerank_scores and not scaffold_mode and not has_manifest:
        best_rel = max(rerank_scores)
        if best_rel < _RELEVANCE_FLOOR:
            confidence = min(confidence, 0.35)
            warnings.append(
                f"Evidence relevance is low (reranker best {best_rel:.2f}); "
                "the index may not contain an answer to this question"
            )
        elif best_rel < _RELEVANCE_GOOD:
            confidence = min(confidence, 0.6)
            warnings.append(
                f"Evidence only weakly matches the question (reranker best {best_rel:.2f})"
            )

    confidence = max(0.0, min(0.90, confidence))  # retrieval alone cannot claim certainty
    pending = [p for p in (hop_pending or []) if p]
    if (pending or owner_only_read) and not scaffold_mode:
        confidence = min(confidence, 0.55)
        if pending:
            warnings.append("Unread hops: " + ", ".join(str(p) for p in pending[:6]))
        elif owner_only_read:
            warnings.append("Only one file was read; related usages were not opened")
    if confidence < 0.45 and not scaffold_mode:
        warnings.append(
            "Evidence confidence is low — answer only from cited Prism spans; "
            "say if the index does not contain enough detail"
        )
    return round(confidence, 3), warnings


def is_low_confidence(confidence: float) -> bool:
    return confidence < 0.45
