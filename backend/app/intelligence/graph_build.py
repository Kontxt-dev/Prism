"""Build symbol/edge payloads from parsed files with cross-file resolution."""

from __future__ import annotations

from typing import Any

from app.core.enums import EdgeConfidence, EdgeType
from app.intelligence.cross_file import (
    resolve_cross_file_calls,
    resolve_cross_file_uses,
    resolve_js_cross_file,
)
from app.intelligence.hashing import edge_id, sha256_text, symbol_id
from app.intelligence.parser import ParsedFile
from app.intelligence.test_paths import (
    guess_mirror_test_paths,
    is_test_file,
    production_symbol_candidates,
)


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
                "receiver": sym.receiver,
                "scope": sym.scope,
                "start_line": sym.start_line,
                "end_line": sym.end_line,
                "signature": sym.signature,
                "docstring": sym.docstring,
                "body_snippet": sym.body_snippet,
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

    for child_q, iface_name in parsed.implements:
        child_sid = qname_to_sid.get(child_q)
        if child_sid:
            edges.append(
                {
                    "edge_id": edge_id(child_sid, iface_name, EdgeType.IMPLEMENTS),
                    "from_symbol_id": child_sid,
                    "to_qualified_name": iface_name,
                    "edge_type": EdgeType.IMPLEMENTS,
                    "confidence": 0.92,
                    "confidence_label": EdgeConfidence.EXTRACTED,
                }
            )

    if module_sid:
        for export_q in parsed.exports:
            export_sid = qname_to_sid.get(export_q) or name_to_sid.get(export_q)
            edges.append(
                {
                    "edge_id": edge_id(module_sid, export_sid or export_q, EdgeType.EXPORTS),
                    "from_symbol_id": module_sid,
                    "edge_type": EdgeType.EXPORTS,
                    "confidence": 0.95,
                    "confidence_label": EdgeConfidence.EXTRACTED,
                    **(
                        {"to_symbol_id": export_sid}
                        if export_sid
                        else {"to_qualified_name": export_q}
                    ),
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


def _module_symbol(symbols: list[dict[str, Any]]) -> str | None:
    for sym in symbols:
        if sym.get("kind") == "module":
            return sym["symbol_id"]
    return symbols[0]["symbol_id"] if symbols else None


def _append_test_edge(
    edges: list[dict[str, Any]],
    seen: set[str],
    *,
    test_symbol_id: str,
    prod_symbol_id: str,
    confidence: float = 0.75,
) -> None:
    eid = edge_id(test_symbol_id, prod_symbol_id, EdgeType.TESTS)
    if eid in seen:
        return
    seen.add(eid)
    edges.append(
        {
            "edge_id": eid,
            "from_symbol_id": test_symbol_id,
            "to_symbol_id": prod_symbol_id,
            "edge_type": EdgeType.TESTS,
            "confidence": confidence,
            "confidence_label": EdgeConfidence.INFERRED,
        }
    )


def build_test_edges(
    *,
    symbols_by_file: dict[str, list[dict[str, Any]]],
    uses_edges: list[dict[str, Any]],
    call_edges: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Link test-file symbols to production symbols via USES, CALLS, and naming heuristics."""
    test_paths = {path for path in symbols_by_file if is_test_file(path)}
    prod_paths = {path for path in symbols_by_file if not is_test_file(path)}
    if not test_paths:
        return []

    symbol_path: dict[str, str] = {}
    symbols_by_path: dict[str, list[dict[str, Any]]] = {}
    for path, syms in symbols_by_file.items():
        symbols_by_path[path] = syms
        for sym in syms:
            symbol_path[sym["symbol_id"]] = path

    edges: list[dict[str, Any]] = []
    seen: set[str] = set()

    def link_test_to_prod(test_sym: str, prod_sym: str, *, confidence: float = 0.75) -> None:
        test_path = symbol_path.get(test_sym)
        prod_path = symbol_path.get(prod_sym)
        if not test_path or not prod_path:
            return
        if test_path not in test_paths or is_test_file(prod_path):
            return
        _append_test_edge(edges, seen, test_symbol_id=test_sym, prod_symbol_id=prod_sym, confidence=confidence)

    for edge in uses_edges:
        if edge.get("edge_type") != EdgeType.USES:
            continue
        src = edge.get("from_symbol_id")
        tgt = edge.get("to_symbol_id")
        if src and tgt:
            link_test_to_prod(src, tgt)

    for edge in call_edges or []:
        if edge.get("edge_type") != EdgeType.CALLS:
            continue
        src = edge.get("from_symbol_id")
        tgt = edge.get("to_symbol_id")
        if src and tgt:
            link_test_to_prod(src, tgt, confidence=0.8)

    known_paths = set(symbols_by_file.keys())
    for prod_path in prod_paths:
        prod_sym = _module_symbol(symbols_by_path.get(prod_path) or [])
        if not prod_sym:
            continue
        for guessed in guess_mirror_test_paths(prod_path):
            if guessed not in test_paths and guessed not in known_paths:
                continue
            test_sym = _module_symbol(symbols_by_path.get(guessed) or [])
            if test_sym:
                link_test_to_prod(test_sym, prod_sym, confidence=0.65)

    # Name-based: test_foo / TestUser → foo / User in production files
    prod_by_name: dict[str, list[dict[str, Any]]] = {}
    for path in prod_paths:
        for sym in symbols_by_path.get(path) or []:
            if sym.get("kind") == "module":
                continue
            prod_by_name.setdefault(sym["name"], []).append(sym)
            qn = sym.get("qualified_name") or ""
            if qn and qn != sym["name"]:
                short = qn.split(".")[-1]
                prod_by_name.setdefault(short, []).append(sym)

    for test_path in test_paths:
        for test_sym in symbols_by_path.get(test_path) or []:
            if test_sym.get("kind") == "module":
                continue
            for candidate in production_symbol_candidates(test_sym["name"]):
                matches = prod_by_name.get(candidate) or []
                # Prefer unique matches
                unique = {m["symbol_id"]: m for m in matches}
                if len(unique) == 1:
                    link_test_to_prod(
                        test_sym["symbol_id"],
                        next(iter(unique)),
                        confidence=0.78,
                    )

    return edges


def resolve_type_edges(edges: list[dict[str, Any]], symbols_by_file: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """Attach to_symbol_id for INHERITS/IMPLEMENTS when a unique type name exists."""
    by_name: dict[str, list[dict[str, Any]]] = {}
    for syms in symbols_by_file.values():
        for sym in syms:
            if sym.get("kind") in {"class", "interface"}:
                by_name.setdefault(sym["name"], []).append(sym)
                by_name.setdefault(sym["qualified_name"], []).append(sym)

    resolved: list[dict[str, Any]] = []
    for edge in edges:
        if edge.get("edge_type") not in {EdgeType.INHERITS, EdgeType.IMPLEMENTS}:
            continue
        if edge.get("to_symbol_id"):
            continue
        name = edge.get("to_qualified_name")
        if not name:
            continue
        matches = by_name.get(name) or []
        unique = {m["symbol_id"]: m for m in matches}
        if len(unique) != 1:
            continue
        to_sid = next(iter(unique))
        updated = dict(edge)
        updated["to_symbol_id"] = to_sid
        updated["confidence"] = min(1.0, float(edge.get("confidence") or 0.9) + 0.05)
        updated["confidence_label"] = EdgeConfidence.EXTRACTED
        updated["edge_id"] = edge_id(edge["from_symbol_id"], to_sid, edge["edge_type"])
        resolved.append(updated)
    return resolved


def _drop_superseded_ambiguous_calls(
    edges: list[dict[str, Any]],
    resolved_calls: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    superseded = {
        (e["from_symbol_id"], e.get("to_qualified_name", "").lower())
        for e in resolved_calls
        if e.get("to_symbol_id")
    }
    if not superseded:
        return edges
    kept: list[dict[str, Any]] = []
    for edge in edges:
        if (
            edge.get("edge_type") == EdgeType.CALLS
            and not edge.get("to_symbol_id")
            and (edge["from_symbol_id"], (edge.get("to_qualified_name") or "").lower()) in superseded
        ):
            continue
        kept.append(edge)
    return kept


def build_cross_file_edges(
    *,
    project_id: str,
    symbols_by_file: dict[str, list[dict[str, Any]]],
    imports_by_file: dict[str, list[str]],
    edges: list[dict[str, Any]] | None = None,
    root_path: str | None = None,
) -> list[dict[str, Any]]:
    from app.intelligence.scip import load_precise_edges_for_root

    cross_edges = resolve_cross_file_uses(
        project_id=project_id,
        file_paths=list(symbols_by_file.keys()),
        symbols_by_file=symbols_by_file,
        imports_by_file=imports_by_file,
        symbol_id_fn=lambda *_: "",
        edge_id_fn=edge_id,
    )
    cross_edges.extend(
        resolve_js_cross_file(
            symbols_by_file=symbols_by_file,
            imports_by_file=imports_by_file,
            edge_id_fn=edge_id,
        )
    )
    resolved_calls: list[dict[str, Any]] = []
    if edges is not None:
        resolved_calls = resolve_cross_file_calls(
            symbols_by_file=symbols_by_file,
            imports_by_file=imports_by_file,
            edges=edges,
            edge_id_fn=edge_id,
        )
        cross_edges.extend(resolved_calls)
        cross_edges.extend(resolve_type_edges(edges, symbols_by_file))
    uses_only = [e for e in cross_edges if e.get("edge_type") == EdgeType.USES]
    cross_edges.extend(
        build_test_edges(
            symbols_by_file=symbols_by_file,
            uses_edges=uses_only,
            call_edges=resolved_calls,
        )
    )
    precise = load_precise_edges_for_root(root_path, symbols_by_file=symbols_by_file)
    if precise:
        cross_edges.extend(precise)
    return cross_edges
