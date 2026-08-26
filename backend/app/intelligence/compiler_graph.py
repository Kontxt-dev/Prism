"""Compiler-first SCIP capability tiers and confidence-aware graph helpers."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any


class CapabilityTier(StrEnum):
    A_COMPILER = "A_compiler_scip"  # SCIP/compiler-grade defs/refs
    B_AST = "B_ast_resolved"  # Tree-sitter + resolved imports/calls
    C_TEXT = "C_syntax_text"  # syntax/text-only fallback
    UNSUPPORTED = "unsupported"


_LANGUAGE_TIER: dict[str, CapabilityTier] = {
    "go": CapabilityTier.A_COMPILER,
    "java": CapabilityTier.A_COMPILER,
    "typescript": CapabilityTier.A_COMPILER,
    "javascript": CapabilityTier.A_COMPILER,
    "python": CapabilityTier.B_AST,
    "rust": CapabilityTier.B_AST,
    "ruby": CapabilityTier.B_AST,
    "php": CapabilityTier.B_AST,
    "c": CapabilityTier.B_AST,
    "cpp": CapabilityTier.B_AST,
    "csharp": CapabilityTier.C_TEXT,
    "kotlin": CapabilityTier.C_TEXT,
    "scala": CapabilityTier.C_TEXT,
}


@dataclass(frozen=True)
class GraphEdge:
    from_symbol: str
    to_symbol: str
    edge_type: str
    confidence: float
    provenance: str  # compiler|ast|inferred
    file_path: str | None = None
    start_line: int | None = None
    end_line: int | None = None


def language_capability_tier(language: str | None) -> CapabilityTier:
    if not language:
        return CapabilityTier.UNSUPPORTED
    return _LANGUAGE_TIER.get(language.lower(), CapabilityTier.C_TEXT)


def edge_confidence_for_provenance(provenance: str) -> float:
    mapping = {
        "compiler": 0.98,
        "scip": 0.98,
        "ast": 0.75,
        "inferred": 0.45,
        "heuristic": 0.35,
    }
    return mapping.get((provenance or "").lower(), 0.4)


def normalize_graph_edge(row: dict[str, Any]) -> GraphEdge:
    provenance = str(row.get("provenance") or row.get("confidence_label") or "inferred")
    if provenance in {"extracted", "EXTRACTED"}:
        provenance = "compiler"
    conf = float(row.get("confidence") or edge_confidence_for_provenance(provenance))
    return GraphEdge(
        from_symbol=str(row.get("from_symbol") or row.get("from_symbol_id") or ""),
        to_symbol=str(row.get("to_symbol") or row.get("to_symbol_id") or row.get("to_qualified_name") or ""),
        edge_type=str(row.get("edge_type") or "uses"),
        confidence=conf,
        provenance=provenance,
        file_path=row.get("file_path"),
        start_line=row.get("start_line"),
        end_line=row.get("end_line"),
    )


def expand_ego_neighborhood(
    edges: list[GraphEdge],
    seed_symbols: list[str],
    *,
    max_hops: int = 2,
    min_confidence: float = 0.5,
) -> list[GraphEdge]:
    """Directional k-hop expansion that drops low-confidence inferred noise."""
    seeds = {s for s in seed_symbols if s}
    if not seeds:
        return []
    kept: list[GraphEdge] = []
    frontier = set(seeds)
    seen_nodes = set(seeds)
    for _ in range(max_hops):
        nxt: set[str] = set()
        for edge in edges:
            if edge.confidence < min_confidence:
                continue
            if edge.from_symbol in frontier and edge.to_symbol not in seen_nodes:
                kept.append(edge)
                nxt.add(edge.to_symbol)
            elif edge.to_symbol in frontier and edge.from_symbol not in seen_nodes:
                # Allow reverse only for compiler-proven edges.
                if edge.provenance in {"compiler", "scip"}:
                    kept.append(edge)
                    nxt.add(edge.from_symbol)
        if not nxt:
            break
        seen_nodes |= nxt
        frontier = nxt
    return kept


def repo_map_entries(
    symbols: list[dict[str, Any]],
    edges: list[GraphEdge],
    *,
    token_budget: int = 1200,
) -> list[dict[str, Any]]:
    """Token-budgeted repo map with real signature lines and degree ranking."""
    degree: dict[str, int] = {}
    for edge in edges:
        degree[edge.from_symbol] = degree.get(edge.from_symbol, 0) + 1
        degree[edge.to_symbol] = degree.get(edge.to_symbol, 0) + 1

    ranked = sorted(
        symbols,
        key=lambda s: (
            degree.get(str(s.get("qualified_name") or s.get("name") or ""), 0),
            int(s.get("end_line") or 0) - int(s.get("start_line") or 0),
        ),
        reverse=True,
    )
    out: list[dict[str, Any]] = []
    used = 0
    for sym in ranked:
        sig = str(sym.get("signature") or sym.get("qualified_name") or sym.get("name") or "")
        path = str(sym.get("file_path") or "")
        line = f"{path}:{sym.get('start_line')}-{sym.get('end_line')} {sig}"
        cost = max(1, len(line) // 4)
        if used + cost > token_budget:
            continue
        out.append(
            {
                "file_path": path,
                "qualified_name": sym.get("qualified_name") or sym.get("name"),
                "signature": sig,
                "start_line": sym.get("start_line"),
                "end_line": sym.get("end_line"),
                "degree": degree.get(str(sym.get("qualified_name") or sym.get("name") or ""), 0),
                "capability_tier": language_capability_tier(sym.get("language")).value,
                "map_line": line,
            }
        )
        used += cost
    return out
