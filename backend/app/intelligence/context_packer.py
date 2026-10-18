"""Token-budgeted evidence context packing for grounded answers."""

from __future__ import annotations

from typing import Any

_CHUNK_TEXT_CHAR_LIMIT = 1200
# Ticket/document evidence (Jira ticket descriptions, Notion pages injected
# via ContextAssembler's synthetic "ticket" hit) is prose, not a code
# snippet — the 1200-char code-evidence cap below was silently cutting real
# pages off mid-section (e.g. losing a Notion page's "Known gaps" and "Open
# questions" sections). Only entries tagged kind="ticket" get the larger
# budget; ordinary code evidence is completely unaffected.
_TICKET_CHUNK_TEXT_CHAR_LIMIT = 4000
# Log hits are represented as compact `log_events` cards on AssembledContext.
# Keep packer stubs tiny so they do not crowd out seeded code evidence.
_LOG_CHUNK_TEXT_CHAR_LIMIT = 120


def _estimate_tokens(text: str | None) -> int:
    if not text:
        return 0
    # Cheap approximation: ~4 chars/token for code-ish text.
    return max(1, (len(text) + 3) // 4)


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
) -> dict[str, Any]:
    """
    Build a structured evidence pack:

    - task header
    - compact repository map
    - primary passages (exact spans preferred)
    - related symbols/files
    - definition zone (callees / constants)
    - unresolved ambiguities / coverage warnings
    """
    budget = max(800, token_budget)
    used = 0
    warnings: list[str] = []
    seen_keys: set[str] = set()
    seen_text_hashes: set[str] = set()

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

    def _entry_from_hit(hit: dict[str, Any], *, cost: int) -> dict[str, Any]:
        kind = hit.get("kind")
        if kind == "ticket":
            char_limit = _TICKET_CHUNK_TEXT_CHAR_LIMIT
        elif kind == "log":
            char_limit = _LOG_CHUNK_TEXT_CHAR_LIMIT
        else:
            char_limit = _CHUNK_TEXT_CHAR_LIMIT
        return {
            "symbol_id": hit.get("symbol_id"),
            "qualified_name": hit.get("qualified_name"),
            "file_path": hit.get("file_path"),
            "start_line": hit.get("chunk_start_line") or hit.get("start_line"),
            "end_line": hit.get("chunk_end_line") or hit.get("end_line"),
            "chunk_id": hit.get("chunk_id"),
            "chunk_kind": hit.get("chunk_kind"),
            "chunk_text": (hit.get("chunk_text") or hit.get("body_snippet") or "")[:char_limit] or None,
            "signature": hit.get("signature"),
            "kind": hit.get("kind"),
            "evidence_id": hit.get("evidence_id"),
            "score": hit.get("score"),
            "match_channels": hit.get("match_channels"),
            "channel_scores": hit.get("channel_scores"),
            "definition_reason": hit.get("definition_reason"),
            "tokens": cost,
        }

    def _is_log_hit(hit: dict[str, Any]) -> bool:
        if hit.get("kind") == "log":
            return True
        path = str(hit.get("file_path") or "")
        return "elasticsearch-log" in path or "splunk-log" in path

    for hit in hits:
        key = _hit_key(hit)
        if key in seen_keys:
            continue
        # Incident text lives on AssembledContext.log_events — never spend
        # primary pack slots on raw log bodies (seeded code should win).
        if _is_log_hit(hit):
            if len(related) < max_related and used + 24 <= budget:
                slim = {
                    "symbol_id": hit.get("symbol_id"),
                    "qualified_name": hit.get("qualified_name"),
                    "file_path": hit.get("file_path"),
                    "start_line": hit.get("chunk_start_line") or hit.get("start_line"),
                    "end_line": hit.get("chunk_end_line") or hit.get("end_line"),
                    "evidence_id": hit.get("evidence_id"),
                    "score": hit.get("score"),
                    "kind": "log",
                    "tokens": 24,
                }
                related.append(slim)
                used += 24
                seen_keys.add(key)
            continue
        text = _hit_text(hit)
        text_key = text[:240].strip().lower()
        if text_key and text_key in seen_text_hashes:
            continue
        cost = _estimate_tokens(text) + 24
        path = hit.get("file_path") or ""
        if path_counts.get(path, 0) >= 3 and len(primary) < max_primary:
            if len(related) >= max_related:
                continue

        entry = _entry_from_hit(hit, cost=cost)

        if len(primary) < max_primary and used + cost <= budget:
            primary.append(entry)
            used += cost
            seen_keys.add(key)
            if text_key:
                seen_text_hashes.add(text_key)
            if path:
                path_counts[path] = path_counts.get(path, 0) + 1
        elif len(related) < max_related and used + min(cost, 80) <= budget:
            slim = {
                "symbol_id": entry["symbol_id"],
                "qualified_name": entry["qualified_name"],
                "file_path": entry["file_path"],
                "start_line": entry["start_line"],
                "end_line": entry["end_line"],
                "evidence_id": entry["evidence_id"],
                "score": entry["score"],
                "tokens": min(cost, 80),
            }
            related.append(slim)
            used += slim["tokens"]
            seen_keys.add(key)
            if path:
                path_counts[path] = path_counts.get(path, 0) + 1
        else:
            # A hit too large for the remaining budget must not end packing for
            # the smaller, better-ranked hits behind it. Chunking can emit spans
            # of 1500+ lines, and one of those arriving early used to truncate
            # the whole evidence pack — the precise 10-line hit that answered
            # the question never got considered.
            if len(primary) >= max_primary and len(related) >= max_related:
                break
            continue

    def_budget = min(int(budget * 0.25), max(200, budget - used))
    def_used = 0
    for hit in definition_hits or []:
        if len(definitions) >= max_definitions:
            break
        key = _hit_key(hit)
        if key in seen_keys:
            continue
        text = _hit_text(hit)
        cost = min(_estimate_tokens(text) + 16, 160)
        if def_used + cost > def_budget:
            break
        definitions.append(_entry_from_hit(hit, cost=cost))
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
        },
    }
