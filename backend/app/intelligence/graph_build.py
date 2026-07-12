"""Build symbol/edge payloads from parsed files with cross-file resolution."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from uuid import UUID

from app.core.enums import EdgeConfidence, EdgeType
from app.intelligence.cross_file import resolve_cross_file_uses, resolve_js_cross_file
from app.intelligence.hashing import edge_id, sha256_text, symbol_id
from app.intelligence.parser import ParsedFile


def _confidence_label(score: float, *, inferred: bool = False, ambiguous: bool = False) -> str:
    if ambiguous:
        return EdgeConfidence.AMBIGUOUS
    if inferred or score < 0.85:
        return EdgeConfidence.INFERRED
    return EdgeConfidence.EXTRACTED


def build_file_payload(
    *,
    project_id: str,
    path: str,
    parsed: ParsedFile,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Return (symbols, edges, qname_to_sid) helpers via symbol list."""
    pid = project_id
    symbols: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    qname_to_sid: dict[str, str] = {}
    name_to_sid: dict[str, str] = {}

    for sym in parsed.symbols:
        sid = symbol_id(pid, path, sym.qualified_name, sym.signature_hash)
        qname_to_sid[sym.qualified_name] = sid
        name_to_sid[sym.name] = sid
        symbols.append(
            {
                "symbol_id": sid,
                "file_path": path,
                "kind": sym.kind,
                "name": sym.name,
                "qualified_name": sym.qualified_name,
                "start_line": sym.start_line,
                "end_line": sym.end_line,
                "signature": sym.signature,
                "docstring": sym.docstring,
                "signature_hash": sym.signature_hash,
            }
        )

    module_sid = next((s["symbol_id"] for s in symbols if s["kind"] == "module"), None)
    if not module_sid and symbols:
        module_sid = symbols[0]["symbol_id"]

    if module_sid:
        for imp in parsed.imports:
            edges.append(
                {
                    "edge_id": edge_id(module_sid, imp, EdgeType.IMPORTS),
                    "from_symbol_id": module_sid,
                    "to_qualified_name": imp,
                    "edge_type": EdgeType.IMPORTS,
                    "confidence": 0.95,
                    "confidence_label": EdgeConfidence.EXTRACTED,
                }
            )

    for parent_q, child_q in parsed.contains:
        parent_sid = qname_to_sid.get(parent_q) or name_to_sid.get(parent_q.split(".")[-1])
        child_sid = qname_to_sid.get(child_q)
        if parent_sid and child_sid:
            edges.append(
                {
                    "edge_id": edge_id(parent_sid, child_sid, EdgeType.CONTAINS),
                    "from_symbol_id": parent_sid,
                    "to_symbol_id": child_sid,
                    "edge_type": EdgeType.CONTAINS,
                    "confidence": 1.0,
                    "confidence_label": EdgeConfidence.EXTRACTED,
                }
            )

    for child_q, base_name in parsed.inherits:
        child_sid = qname_to_sid.get(child_q)
        if child_sid:
            edges.append(
                {
                    "edge_id": edge_id(child_sid, base_name, EdgeType.INHERITS),
                    "from_symbol_id": child_sid,
                    "to_qualified_name": base_name,
                    "edge_type": EdgeType.INHERITS,
                    "confidence": 0.9,
                    "confidence_label": EdgeConfidence.EXTRACTED,
                }
            )

    symbol_hashes = {sym.qualified_name: sym.signature_hash for sym in parsed.symbols}
    for caller_q, callee_q in parsed.calls:
        caller_hash = symbol_hashes.get(caller_q, sha256_text(caller_q))
        caller_sid = symbol_id(pid, path, caller_q, caller_hash)
        callee_sid = qname_to_sid.get(callee_q)
        edge: dict[str, Any] = {
            "edge_id": edge_id(caller_sid, callee_sid or callee_q, EdgeType.CALLS),
            "from_symbol_id": caller_sid,
            "edge_type": EdgeType.CALLS,
            "confidence": 0.8,
            "confidence_label": EdgeConfidence.INFERRED,
        }
        if callee_sid:
            edge["to_symbol_id"] = callee_sid
        else:
            edge["to_qualified_name"] = callee_q
            edge["confidence"] = 0.5
            edge["confidence_label"] = EdgeConfidence.AMBIGUOUS
        edges.append(edge)

    return symbols, edges, qname_to_sid


def build_cross_file_edges(
    *,
    project_id: str,
    symbols_by_file: dict[str, list[dict[str, Any]]],
    imports_by_file: dict[str, list[str]],
) -> list[dict[str, Any]]:
    edges = resolve_cross_file_uses(
        project_id=project_id,
        file_paths=list(symbols_by_file.keys()),
        symbols_by_file=symbols_by_file,
        imports_by_file=imports_by_file,
        symbol_id_fn=lambda *_: "",
        edge_id_fn=edge_id,
    )
    edges.extend(
        resolve_js_cross_file(
            symbols_by_file=symbols_by_file,
            imports_by_file=imports_by_file,
            edge_id_fn=edge_id,
        )
    )
    return edges
