"""Token-budgeted evidence context packing for grounded answers.

Coverage-aware knapsack: force-include obligation proofs, then MMR fill,
with question-aware extractive trimming (never LLM-rewrites code).
"""

from __future__ import annotations

import re
from typing import Any

from app.config import settings


def _estimate_tokens(text: str | None) -> int:
    if not text:
        return 0
    # Cheap approximation: ~4 chars/token for code-ish text.
    return max(1, (len(text) + 3) // 4)


def estimate_pack_tokens(text: str | None) -> int:
    """Public alias for eval harnesses."""
    return _estimate_tokens(text)


def _hit_key(hit: dict[str, Any]) -> str:
    return str(
        hit.get("hit_id")
        or hit.get("chunk_id")
        or hit.get("symbol_id")
        or f"{hit.get('file_path')}:{hit.get('start_line')}"
    )


def _hit_text(hit: dict[str, Any]) -> str:
    parts = [
        hit.get("qualified_name"),
        hit.get("signature"),
        hit.get("chunk_text") or hit.get("body_snippet"),
        hit.get("summary"),
        hit.get("file_path"),
    ]
    return "\n".join(str(p) for p in parts if p)


def _query_tokens(query: str) -> list[str]:
    return [
        t.lower()
        for t in re.findall(r"[A-Za-z_][A-Za-z0-9_./:-]{2,}", query or "")
        if len(t) >= 3
    ][:24]


def _extractive_trim(
    text: str,
    query: str,
    *,
    max_chars: int,
    aggressive: bool = False,
) -> str:
    """Keep query-overlapping line windows; never invent text."""
    if not text:
        return ""
    if len(text) <= max_chars and not aggressive:
        return text
    lines = text.splitlines()
    if not lines:
        return text[:max_chars]
    tokens = _query_tokens(query)
    window = max(2, int(getattr(settings, "retrieval_extractive_window_lines", 8) or 8))
    if aggressive:
        window = max(2, window // 2)
        max_chars = min(max_chars, 400)
    hit_idxs: list[int] = []
    if tokens:
        lower_lines = [ln.lower() for ln in lines]
        for i, ln in enumerate(lower_lines):
            if any(tok in ln for tok in tokens):
                hit_idxs.append(i)
    if not hit_idxs:
        # Prefer signature-ish head + tail when no overlap.
        if aggressive and len(lines) > 6:
            keep = lines[:3] + ["# ..."] + lines[-2:]
            out = "\n".join(keep)
            return out[:max_chars]
        return text[:max_chars]
    selected: set[int] = set()
    for i in hit_idxs[:6]:
        for j in range(max(0, i - window), min(len(lines), i + window + 1)):
            selected.add(j)
    ordered = sorted(selected)
    chunks: list[str] = []
    prev = -2
    for i in ordered:
        if prev >= 0 and i > prev + 1:
            chunks.append("# ...")
        chunks.append(lines[i])
        prev = i
    out = "\n".join(chunks)
    return out[:max_chars] if len(out) > max_chars else out


def _token_overlap(a: str, b: str) -> float:
    ta = set(re.findall(r"[a-z0-9_]{3,}", (a or "").lower()))
    tb = set(re.findall(r"[a-z0-9_]{3,}", (b or "").lower()))
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / max(1, len(ta | tb))


def _mmr_score(
    hit: dict[str, Any],
    selected: list[dict[str, Any]],
    *,
    lambda_: float,
) -> float:
    rel = float(hit.get("score") or 0.0)
    if "obligation" in (hit.get("match_channels") or []) or hit.get("_coverage_forced"):
        rel += 0.5
    if not selected:
        return rel
    red = 0.0
    hit_path = (hit.get("file_path") or "").lower()
    hit_blob = _hit_text(hit)
    for s in selected:
        if hit_path and hit_path == (s.get("file_path") or "").lower():
            red = max(red, 0.85)
        red = max(red, _token_overlap(hit_blob, _hit_text(s)))
    return lambda_ * rel - (1.0 - lambda_) * red


def _obligation_proof_score(hit: dict[str, Any], obl: Any) -> float:
    blob = (_hit_text(hit) + " " + str(hit.get("file_path") or "")).lower()
    proof = list(getattr(obl, "proof_terms", ()) or ()) or list(
        getattr(obl, "search_terms", ()) or ()
    )
    if not proof and not getattr(obl, "path_hints", ()):
        return 0.0
    matched = sum(1 for t in proof if t and t.lower() in blob)
    path_hit = any(
        p and p.lower() in blob for p in (getattr(obl, "path_hints", ()) or ())
    )
    if matched == 0 and not path_hit:
        return 0.0
    return matched * 2.0 + (0.5 if path_hit else 0.0) + float(hit.get("score") or 0.0) * 0.01


def select_obligation_proof_hits(
    obligation_plan: Any | None,
    hits: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Best proving hit per must-ground obligation (may be empty)."""
    if obligation_plan is None:
        return []
    obligations = list(getattr(obligation_plan, "obligations", None) or [])
    forced: list[dict[str, Any]] = []
    used_keys: set[str] = set()
    for obl in obligations:
        if not getattr(obl, "must_ground", True):
            continue
        best: dict[str, Any] | None = None
        best_score = 0.0
        for hit in hits:
            key = _hit_key(hit)
            if key in used_keys:
                continue
            sc = _obligation_proof_score(hit, obl)
            if sc > best_score:
                best_score = sc
                best = hit
        if best is not None and best_score > 0:
            row = dict(best)
            channels = set(row.get("match_channels") or [])
            channels.add("obligation")
            channels.add("coverage_forced")
            row["match_channels"] = sorted(channels)
            row["_coverage_forced"] = True
            row["_obligation_id"] = getattr(obl, "id", None)
            forced.append(row)
            used_keys.add(_hit_key(row))
    return forced


def pack_evidence_context(
    *,
    query: str,
    hits: list[dict[str, Any]],
    repo_map: dict[str, Any] | None = None,
    query_class: str | None = None,
    token_budget: int = 6000,
    max_primary: int = 12,
    max_related: int = 8,
    definition_hits: list[dict[str, Any]] | None = None,
    max_definitions: int = 8,
    grounded_entities: list[str] | None = None,
    uncovered_entities: list[str] | None = None,
    obligation_plan: Any | None = None,
) -> dict[str, Any]:
    """
    Build a structured evidence pack:

    - task header
    - compact repository map
    - primary passages (coverage-forced first, then MMR)
    - related symbols/files
    - definition zone (callees / constants)
    - unresolved ambiguities / coverage warnings
    """
    budget = max(800, token_budget)
    used = 0
    warnings: list[str] = []
    seen_keys: set[str] = set()
    seen_text_hashes: set[str] = set()
    mmr_lambda = float(getattr(settings, "retrieval_pack_mmr_lambda", 0.7) or 0.7)

    header = {
        "query": query,
        "query_class": query_class,
        "hit_count": len(hits),
    }
    used += _estimate_tokens(query) + 40

    map_section: dict[str, Any] = {"files": [], "symbols": []}
    if repo_map:
        for item in (repo_map.get("files") or [])[:8]:
            cost = 12
            if used + cost > budget * 0.25:
                break
            map_section["files"].append(item)
            used += cost
        for item in (repo_map.get("symbols") or [])[:12]:
            cost = 16
            if used + cost > budget * 0.35:
                break
            map_section["symbols"].append(item)
            used += cost

    primary: list[dict[str, Any]] = []
    related: list[dict[str, Any]] = []
    definitions: list[dict[str, Any]] = []
    path_counts: dict[str, int] = {}
    forced_slots = 0

    def _chunk_for_hit(hit: dict[str, Any], *, aggressive: bool = False) -> str:
        raw = hit.get("chunk_text") or hit.get("body_snippet") or ""
        max_chars = 400 if aggressive else 1200
        return _extractive_trim(str(raw), query, max_chars=max_chars, aggressive=aggressive)

    def _entry_from_hit(hit: dict[str, Any], *, cost: int, aggressive: bool = False) -> dict[str, Any]:
        chunk = _chunk_for_hit(hit, aggressive=aggressive) or None
        return {
            "symbol_id": hit.get("symbol_id"),
            "qualified_name": hit.get("qualified_name"),
            "file_path": hit.get("file_path"),
            "start_line": hit.get("chunk_start_line") or hit.get("start_line"),
            "end_line": hit.get("chunk_end_line") or hit.get("end_line"),
            "chunk_id": hit.get("chunk_id"),
            "chunk_kind": hit.get("chunk_kind"),
            "chunk_text": chunk,
            "signature": hit.get("signature"),
            "kind": hit.get("kind"),
            "evidence_id": hit.get("evidence_id"),
            "score": hit.get("score"),
            "match_channels": hit.get("match_channels"),
            "channel_scores": hit.get("channel_scores"),
            "definition_reason": hit.get("definition_reason"),
            "obligation_id": hit.get("_obligation_id"),
            "tokens": cost,
        }

    def _try_add_primary(hit: dict[str, Any], *, force: bool = False) -> bool:
        nonlocal used, forced_slots
        key = _hit_key(hit)
        if key in seen_keys:
            return False
        if len(primary) >= max_primary:
            return False
        text = _hit_text(hit)
        text_key = text[:240].strip().lower()
        if text_key and text_key in seen_text_hashes and not force:
            return False
        path = hit.get("file_path") or ""
        if path_counts.get(path, 0) >= 3 and not force:
            return False
        # Prefer extractive when budget is tight.
        aggressive = used > budget * 0.55
        chunk = _chunk_for_hit(hit, aggressive=aggressive)
        cost = _estimate_tokens(chunk or text) + 24
        if not force and used + cost > budget:
            # Retry with aggressive trim.
            chunk = _chunk_for_hit(hit, aggressive=True)
            cost = _estimate_tokens(chunk or "") + 24
            if used + cost > budget:
                return False
            aggressive = True
        elif force and used + cost > budget:
            chunk = _chunk_for_hit(hit, aggressive=True)
            cost = min(_estimate_tokens(chunk or "") + 24, max(80, budget - used))
            if cost <= 0 or used >= budget:
                return False
            aggressive = True
        entry = _entry_from_hit(hit, cost=cost, aggressive=aggressive)
        if aggressive and chunk:
            entry["chunk_text"] = chunk
        primary.append(entry)
        used += cost
        seen_keys.add(key)
        if text_key:
            seen_text_hashes.add(text_key)
        if path:
            path_counts[path] = path_counts.get(path, 0) + 1
        if force or hit.get("_coverage_forced"):
            forced_slots += 1
        return True

    # Phase A — coverage fill (obligation proofs first).
    forced_hits = select_obligation_proof_hits(obligation_plan, hits)
    selected_for_mmr: list[dict[str, Any]] = []
    for hit in forced_hits:
        if _try_add_primary(hit, force=True):
            selected_for_mmr.append(hit)

    # Phase B — complementary MMR fill from remaining hits.
    remaining = [h for h in hits if _hit_key(h) not in seen_keys]
    while len(primary) < max_primary and remaining and used < budget:
        best_i = -1
        best_sc = float("-inf")
        for i, hit in enumerate(remaining):
            sc = _mmr_score(hit, selected_for_mmr, lambda_=mmr_lambda)
            if sc > best_sc:
                best_sc = sc
                best_i = i
        if best_i < 0:
            break
        hit = remaining.pop(best_i)
        path = hit.get("file_path") or ""
        if path_counts.get(path, 0) >= 3:
            # Divert to related if primary path-saturated.
            if len(related) < max_related and used + 40 <= budget:
                key = _hit_key(hit)
                if key not in seen_keys:
                    related.append(
                        {
                            "symbol_id": hit.get("symbol_id"),
                            "qualified_name": hit.get("qualified_name"),
                            "file_path": hit.get("file_path"),
                            "start_line": hit.get("chunk_start_line") or hit.get("start_line"),
                            "end_line": hit.get("chunk_end_line") or hit.get("end_line"),
                            "evidence_id": hit.get("evidence_id"),
                            "score": hit.get("score"),
                            "tokens": 40,
                        }
                    )
                    used += 40
                    seen_keys.add(key)
                    path_counts[path] = path_counts.get(path, 0) + 1
            continue
        if _try_add_primary(hit, force=False):
            selected_for_mmr.append(hit)
        else:
            # Budget exhausted for primary — try slim related.
            if len(related) < max_related and used + 40 <= budget:
                key = _hit_key(hit)
                if key not in seen_keys:
                    related.append(
                        {
                            "symbol_id": hit.get("symbol_id"),
                            "qualified_name": hit.get("qualified_name"),
                            "file_path": hit.get("file_path"),
                            "start_line": hit.get("chunk_start_line") or hit.get("start_line"),
                            "end_line": hit.get("chunk_end_line") or hit.get("end_line"),
                            "evidence_id": hit.get("evidence_id"),
                            "score": hit.get("score"),
                            "tokens": 40,
                        }
                    )
                    used += 40
                    seen_keys.add(key)
                    if path:
                        path_counts[path] = path_counts.get(path, 0) + 1
            else:
                break

    # Fill related from leftovers (slim).
    for hit in remaining:
        if len(related) >= max_related or used >= budget:
            break
        key = _hit_key(hit)
        if key in seen_keys:
            continue
        cost = 40
        if used + cost > budget:
            break
        related.append(
            {
                "symbol_id": hit.get("symbol_id"),
                "qualified_name": hit.get("qualified_name"),
                "file_path": hit.get("file_path"),
                "start_line": hit.get("chunk_start_line") or hit.get("start_line"),
                "end_line": hit.get("chunk_end_line") or hit.get("end_line"),
                "evidence_id": hit.get("evidence_id"),
                "score": hit.get("score"),
                "tokens": cost,
            }
        )
        used += cost
        seen_keys.add(key)

    # Phase C — definitions (unchanged soft caps).
    def_budget = min(int(budget * 0.25), max(200, budget - used))
    def_used = 0
    for hit in definition_hits or []:
        if len(definitions) >= max_definitions:
            break
        key = _hit_key(hit)
        if key in seen_keys:
            continue
        trimmed = _extractive_trim(
            str(hit.get("chunk_text") or hit.get("body_snippet") or ""),
            query,
            max_chars=400,
            aggressive=True,
        )
        cost = min(_estimate_tokens(trimmed) + 16, 160)
        if def_used + cost > def_budget:
            break
        entry = _entry_from_hit(hit, cost=cost, aggressive=True)
        entry["chunk_text"] = trimmed or entry.get("chunk_text")
        definitions.append(entry)
        def_used += cost
        used += cost
        seen_keys.add(key)

    if not primary:
        warnings.append("No primary evidence passages packed; index may be incomplete for this query")
    if len({p.get("file_path") for p in primary if p.get("file_path")}) < 2 and len(hits) > 4:
        warnings.append("Low file diversity in packed evidence")
    ambiguous = [
        h
        for h in hits[:10]
        if h.get("qualified_name")
        and sum(1 for x in hits if x.get("qualified_name") == h.get("qualified_name")) > 1
    ]
    if ambiguous:
        warnings.append("Ambiguous symbol names present; cite exact file spans")
    if uncovered_entities:
        warnings.append("Uncovered query entities: " + ", ".join(uncovered_entities[:8]))

    duplicate_ratio = 0.0
    if hits:
        unique = len({_hit_key(h) for h in hits})
        duplicate_ratio = max(0.0, 1.0 - (unique / max(1, len(hits))))

    return {
        "header": header,
        "repository_map": map_section,
        "primary_evidence": primary,
        "related_evidence": related,
        "definitions": definitions,
        "warnings": warnings,
        "token_estimate": used,
        "token_budget": budget,
        "coverage": {
            "packed_primary": len(primary),
            "packed_related": len(related),
            "packed_definitions": len(definitions),
            "input_hits": len(hits),
            "duplicate_hit_ratio": round(duplicate_ratio, 3),
            "unique_files": len({p.get("file_path") for p in primary if p.get("file_path")}),
            "grounded_entities": list(grounded_entities or []),
            "uncovered_entities": list(uncovered_entities or []),
            "forced_slots": forced_slots,
        },
    }
