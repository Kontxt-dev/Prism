"""RepoCoder-style iterative second-pass retrieval expansion + answerability."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class AnswerabilityResult:
    answerable: bool
    grounded_entities: list[str] = field(default_factory=list)
    missing_entities: list[str] = field(default_factory=list)
    followup_searches: list[str] = field(default_factory=list)
    reason: str = ""
    source: str = "heuristic"  # heuristic | llm


def should_iterate(
    hits: list[dict[str, Any]],
    *,
    min_hits: int = 3,
    min_best_score: float = 0.08,
    require_symbol_diversity: int = 2,
) -> bool:
    """Return True when first-pass evidence coverage looks weak (shape heuristic)."""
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


def heuristic_answerability(
    query: str,
    hits: list[dict[str, Any]],
    *,
    pack: dict[str, Any] | None = None,
) -> AnswerabilityResult:
    """Deterministic answerability when LLM is unavailable."""
    from app.intelligence.query_literals import extract_query_literals

    literals = extract_query_literals(query)
    terms = literals.pin_terms(limit=10)
    blob_parts: list[str] = []
    for h in hits[:16]:
        blob_parts.append(
            " ".join(
                str(h.get(k) or "")
                for k in (
                    "qualified_name",
                    "name",
                    "file_path",
                    "signature",
                    "chunk_text",
                    "body_snippet",
                    "summary",
                )
            )
        )
    for zone in ("primary_evidence", "definitions", "related_evidence"):
        for item in ((pack or {}).get(zone) or []):
            blob_parts.append(
                " ".join(
                    str(item.get(k) or "")
                    for k in ("qualified_name", "file_path", "chunk_text", "signature")
                )
            )
    blob = "\n".join(blob_parts).lower()
    grounded: list[str] = []
    missing: list[str] = []
    for term in terms:
        if term.lower() in blob:
            grounded.append(term)
        else:
            missing.append(term)

    # Prefer packs that include at least one non-test definition/constant.
    has_impl_def = False
    for h in hits[:12]:
        path = (h.get("file_path") or "").lower()
        kind = (h.get("kind") or "").lower()
        if "/test" in path or "/example" in path or "/demo" in path:
            continue
        if kind in {"function", "method", "class", "constant"} or "definition" in (
            h.get("match_channels") or []
        ):
            has_impl_def = True
            break
    for item in ((pack or {}).get("definitions") or [])[:8]:
        path = (item.get("file_path") or "").lower()
        if "/test" not in path:
            has_impl_def = True
            break

    if terms:
        answerable = bool(hits) and (
            not missing or (len(grounded) >= max(1, len(terms) // 2) and has_impl_def)
        )
        if missing and not has_impl_def:
            answerable = False
        # Soften pipeline-style questions: strong impl packs outweigh missing English pins.
        elif has_impl_def and len(hits) >= 8 and missing:
            answerable = True
    else:
        rerank_scores = [float(h["rerank_score"]) for h in hits[:12] if h.get("rerank_score") is not None]
        if rerank_scores:
            answerable = max(rerank_scores) >= 0.35
        else:
            best_score = max((float(h.get("score") or 0.0) for h in hits), default=0.0)
            answerable = bool(hits) and best_score >= 0.08
    # Strong implementation evidence without pin literals (or empty pin set) still answers.
    if not answerable and has_impl_def and len(hits) >= 8:
        answerable = True
    followups = list(missing[:6])
    if not followups and not answerable:
        followups = terms[:4]
    return AnswerabilityResult(
        answerable=answerable,
        grounded_entities=grounded,
        missing_entities=missing,
        followup_searches=followups,
        reason="heuristic_entity_coverage",
        source="heuristic",
    )


def _path_leaf(path: str) -> str:
    cleaned = (path or "").replace("\\", "/").rstrip("/")
    return cleaned.rsplit("/", 1)[-1] if cleaned else ""


def build_expansion_queries(
    hits: list[dict[str, Any]],
    *,
    original_query: str,
    limit: int = 4,
    missing_entities: list[str] | None = None,
    followup_searches: list[str] | None = None,
) -> list[str]:
    """Build focused follow-up queries from discovered symbols and missing entities."""
    from app.context.concept_expand import expansion_terms
    from app.context.obligations import sanitize_search_terms

    queries: list[str] = []
    seen: set[str] = set()

    def _add(q: str) -> None:
        cleaned = " ".join(q.split()).strip()
        key = cleaned.lower()
        if not cleaned or key in seen or key == original_query.strip().lower():
            return
        seen.add(key)
        queries.append(cleaned)

    # Prefer identifier/path/regex follow-ups only — never English prose phrases.
    sanitized = sanitize_search_terms(
        list(followup_searches or []) + list(missing_entities or []),
        limit=max(limit * 2, 8),
    )
    for term in sanitized:
        _add(term)

    for term in sanitize_search_terms(expansion_terms(original_query)[:6], limit=4):
        _add(term)

    for hit in hits[:12]:
        qname = hit.get("qualified_name")
        if qname:
            leaf = str(qname).split(".")[-1]
            for term in sanitize_search_terms([leaf, str(qname)], limit=2):
                _add(term)
        path = hit.get("file_path")
        if path:
            for term in sanitize_search_terms([str(path), _path_leaf(str(path))], limit=2):
                _add(term)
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
    """Merge second-pass / obligation hits while preserving real secondary scores.

    Previously secondary-only hits were scored as ~boost/(60+rank) (~0.017), so
    obligation fan-out evidence sank below the top-12 window. New hits keep
    max(own_score * boost, tiny rank contrib); existing keys take the max.
    """
    scores: dict[str, float] = {}
    meta: dict[str, dict[str, Any]] = {}

    def _key(row: dict[str, Any]) -> str | None:
        return row.get("hit_id") or row.get("symbol_id") or row.get("chunk_id")

    def _merge_channels(row: dict[str, Any], *extra: str) -> None:
        channels = set(row.get("match_channels") or [])
        channels.update(extra)
        row["match_channels"] = sorted(channels)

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
        own = float(row.get("score") or 0.0)
        rank_contrib = secondary_boost * (1.0 / (60 + rank))
        # Preserve retrieval quality of obligation / expansion hits.
        if own > 0:
            candidate = max(own * max(secondary_boost, 1.0), rank_contrib)
        else:
            candidate = rank_contrib
        channels = set(row.get("match_channels") or [])
        if "obligation" in channels:
            # Mild pin so obligation evidence survives diversify/top-k.
            candidate = max(candidate, own * 1.05 if own > 0 else rank_contrib * 2.0)
        if "scaffold_analog" in channels:
            # The sibling implementation a "build something new" query is
            # modelled on. Without a pin it loses top-k to docs and manifests,
            # which is how "add an HTTP method shortcut" came back citing
            # pyproject.toml instead of the file defining every shortcut.
            candidate = max(candidate, own * 1.05 if own > 0 else rank_contrib * 2.0)

        if key in scores:
            scores[key] = max(scores[key], candidate)
        else:
            scores[key] = candidate

        # Carry the secondary row's own channels across. Merging only the
        # literal "iterative" silently dropped scaffold_analog/_docs/_shared,
        # so nothing downstream could tell what kind of evidence this was.
        if key not in meta:
            meta[key] = dict(row)
            _merge_channels(meta[key], "iterative", *channels)
        else:
            _merge_channels(meta[key], "iterative", *channels)
            # Prefer richer body text from the higher-scoring representation.
            if own >= float(meta[key].get("score") or 0.0):
                for field in (
                    "chunk_text",
                    "body_snippet",
                    "signature",
                    "summary",
                    "qualified_name",
                    "name",
                    "kind",
                    "file_path",
                ):
                    if row.get(field) and not meta[key].get(field):
                        meta[key][field] = row[field]
            for ch in channels:
                _merge_channels(meta[key], ch)

    ordered = sorted(scores.items(), key=lambda item: item[1], reverse=True)
    out: list[dict[str, Any]] = []
    for key, score in ordered[:limit]:
        row = dict(meta[key])
        row["score"] = score
        out.append(row)
    return out
