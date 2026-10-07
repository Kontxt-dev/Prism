"""Per-obligation Voyage rerank + coverage-aware context packing."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

from app.intelligence.obligation_planner import Obligation, RetrievalPlan, obligation_coverage


@dataclass
class PackedEvidence:
    items: list[dict[str, Any]]
    token_estimate: int
    coverage: dict[str, Any]
    per_obligation_top: dict[str, list[str]]


def _estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4)


def select_coverage_pack(
    *,
    plan: RetrievalPlan,
    candidates: list[dict[str, Any]],
    token_budget: int = 6000,
) -> PackedEvidence:
    """Pick a diverse pack that covers obligations under a token budget.

    Unlike naive top-k truncation, if the next item does not fit we continue
    scanning for smaller high-value evidence instead of stopping entirely.
    """
    remaining = list(candidates)
    selected: list[dict[str, Any]] = []
    used = 0
    seen: set[str] = set()
    per_obl: dict[str, list[str]] = {o.id: [] for o in plan.obligations}

    # Round-robin: take best unused hit for each uncovered obligation.
    for _round in range(max(1, plan.pack_budget)):
        progress = False
        for obl in plan.obligations:
            if len(selected) >= plan.pack_budget:
                break
            pick = _best_for_obligation(obl, remaining, seen)
            if pick is None:
                continue
            text = _row_text(pick)
            cost = _estimate_tokens(text) + 24
            if used + cost > token_budget:
                # Skip oversized item; try others later.
                continue
            eid = _evidence_key(pick)
            seen.add(eid)
            selected.append(pick)
            per_obl.setdefault(obl.id, []).append(eid)
            used += cost
            progress = True
        if not progress:
            break

    # Fill remaining budget with globally strong leftovers.
    for row in remaining:
        if len(selected) >= plan.pack_budget:
            break
        eid = _evidence_key(row)
        if eid in seen:
            continue
        text = _row_text(row)
        cost = _estimate_tokens(text) + 24
        if used + cost > token_budget:
            continue
        seen.add(eid)
        selected.append(row)
        used += cost

    selected.sort(key=lambda r: float(r.get("score") or r.get("rerank_score") or 0.0), reverse=True)

    coverage = obligation_coverage(plan, selected)
    return PackedEvidence(
        items=selected,
        token_estimate=used,
        coverage=coverage,
        per_obligation_top=per_obl,
    )


def _row_text(row: dict[str, Any]) -> str:
    for key in ("text", "chunk_text", "body_snippet", "code", "preview", "summary"):
        value = row.get(key)
        if value:
            return str(value)
    return ""


def _evidence_key(row: dict[str, Any]) -> str:
    return str(
        row.get("evidence_id")
        or row.get("chunk_id")
        or row.get("symbol_id")
        or f"{row.get('file_path') or row.get('path')}:{row.get('start_line')}:{row.get('end_line')}"
    )


def _best_for_obligation(
    obl: Obligation,
    rows: list[dict[str, Any]],
    seen: set[str],
) -> dict[str, Any] | None:
    from app.intelligence.subject_grounding import hit_text_blob

    best: dict[str, Any] | None = None
    best_score = -1.0
    terms = [t.lower() for t in obl.search_terms]
    for row in rows:
        eid = _evidence_key(row)
        if eid in seen:
            continue
        blob = hit_text_blob(row).lower()
        term_hits = sum(1 for t in terms if t and t in blob)
        if term_hits == 0:
            continue
        score = float(row.get("score") or row.get("rerank_score") or 0.0) + 0.35 * term_hits
        if score > best_score:
            best_score = score
            best = row
    return best


async def rerank_per_obligation(
    *,
    query: str,
    plan: RetrievalPlan,
    candidates: list[dict[str, Any]],
    voyage_rerank,
    top_k: int | None = None,
) -> list[dict[str, Any]]:
    """Rerank shortlists per obligation, then merge without drowning minority hops."""
    if not candidates:
        return []
    from app.intelligence.retrieval import candidate_key

    limit = top_k or plan.rerank_budget
    merged: dict[str, dict[str, Any]] = {}

    async def _score(local_query: str, shortlist: list[dict[str, Any]]):
        try:
            return await voyage_rerank(local_query, shortlist, top_k=len(shortlist))
        except Exception:
            return [(_evidence_key(r), float(r.get("score") or 0.0)) for r in shortlist]

    jobs: list[tuple[Any, list[dict[str, Any]], dict[str, dict[str, Any]]]] = []
    for obl in plan.obligations:
        shortlist = _prefer_terms(candidates, obl.search_terms, limit=max(20, limit))
        by_any_key: dict[str, dict[str, Any]] = {}
        for i, row in enumerate(shortlist):
            by_any_key[_evidence_key(row)] = row
            by_any_key[candidate_key(row, i)] = row
            if row.get("symbol_id"):
                by_any_key[str(row["symbol_id"])] = row
            if row.get("hit_id"):
                by_any_key[str(row["hit_id"])] = row
            if row.get("chunk_id"):
                by_any_key[str(row["chunk_id"])] = row
        jobs.append((obl, shortlist, by_any_key))

    # The per-obligation rerank calls are independent network round-trips;
    # issue them concurrently instead of one after another. Results are merged
    # in plan order below, so the outcome is identical to the serial version.
    scored_lists = await asyncio.gather(
        *(
            _score(f"{query}\nObligation: {obl.description}", shortlist)
            for obl, shortlist, _ in jobs
        )
    )
    for (obl, _shortlist, by_any_key), scored in zip(jobs, scored_lists):
        for rank, (key, score) in enumerate(scored):
            row = by_any_key.get(str(key))
            if row is None:
                continue
            eid = _evidence_key(row)
            prev = merged.get(eid)
            boost = float(score) + (0.05 * (len(plan.obligations) - rank if rank < 5 else 0))
            if prev is None or boost > float(prev.get("rerank_score") or 0.0):
                enriched = dict(row)
                enriched["rerank_score"] = boost
                enriched["score"] = boost
                channels = set(enriched.get("match_channels") or [])
                channels.add(f"obligation:{obl.id}")
                enriched["match_channels"] = sorted(channels)
                merged[eid] = enriched
    if not merged:
        # Never wipe a non-empty candidate set because of key-format mismatch.
        return list(candidates)[:limit]
    ordered = sorted(merged.values(), key=lambda r: float(r.get("rerank_score") or 0.0), reverse=True)
    return ordered[:limit]


def _prefer_terms(
    rows: list[dict[str, Any]], terms: list[str], *, limit: int
) -> list[dict[str, Any]]:
    terms_l = [t.lower() for t in terms if t]
    def score(row: dict[str, Any]) -> float:
        blob = " ".join(
            str(row.get(k) or "")
            for k in (
                "text",
                "preview",
                "chunk_text",
                "body_snippet",
                "code",
                "name",
                "path",
                "file_path",
            )
        ).lower()
        return float(row.get("score") or 0.0) + sum(0.3 for t in terms_l if t in blob)
    return sorted(rows, key=score, reverse=True)[:limit]
