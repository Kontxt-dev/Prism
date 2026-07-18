"""Phase C structural intelligence tests."""

from __future__ import annotations

import json
from pathlib import Path

from app.intelligence.chunks import build_chunks_for_symbols
from app.intelligence.file_class import classify_file
from app.intelligence.graph_build import build_file_payload, build_test_edges
from app.intelligence.parser import parse_file
from app.intelligence.scip import build_precise_edges, load_precise_references
from app.intelligence.scip_pb2_loader import load_scip_pb2
from app.intelligence.test_paths import production_symbol_candidates


def test_classify_file_categories():
    assert classify_file("app/service.py") == "production"
    assert classify_file("tests/test_service.py") == "test"
    assert classify_file("node_modules/lodash/index.js") == "vendor"
    assert classify_file("api/user_pb2.py") == "generated"


def test_python_method_has_receiver_and_implements():
    source = """
from typing import Protocol

class Writer(Protocol):
    def write(self) -> None: ...

class FileWriter(Writer):
    def write(self) -> None:
        pass
"""
    parsed = parse_file("io.py", "python", source)
    methods = [s for s in parsed.symbols if s.qualified_name == "FileWriter.write"]
    assert methods
    assert methods[0].receiver == "FileWriter"
    assert methods[0].qualified_name == "FileWriter.write"
    assert any(child == "FileWriter" and iface == "Writer" for child, iface in parsed.implements)


def test_go_method_receiver_in_qname():
    source = """
package demo

type User struct{}

func (u *User) Save() {}

func Helper() {}
"""
    parsed = parse_file("user.go", "go", source)
    methods = [s for s in parsed.symbols if s.name == "Save"]
    assert methods
    assert methods[0].receiver == "User"
    assert methods[0].qualified_name == "User.Save"
    assert any(s.kind == "interface" or s.name == "User" for s in parsed.symbols)


def test_js_export_edge():
    source = """
export function loadData() {
  return 1
}
"""
    parsed = parse_file("api.ts", "typescript", source)
    assert "loadData" in parsed.exports
    symbols, edges, _ = build_file_payload(project_id="p", path="api.ts", parsed=parsed)
    assert any(e["edge_type"] == "exports" for e in edges)
    assert any(s["name"] == "loadData" for s in symbols)


def test_chunks_split_and_overview():
    long_body = "word " * 500
    symbols = [
        {
            "symbol_id": "s1",
            "file_path": "a.py",
            "qualified_name": "big",
            "kind": "function",
            "name": "big",
            "signature": "def big():",
            "body_snippet": long_body,
            "start_line": 1,
            "end_line": 40,
        }
    ]
    chunks = build_chunks_for_symbols(project_id="p", symbols=symbols, language_by_path={"a.py": "python"})
    kinds = {c["kind"] for c in chunks}
    assert "symbol_body" in kinds
    assert "file_overview" in kinds
    assert len([c for c in chunks if c["kind"].startswith("symbol_body")]) >= 2


def test_name_based_test_edges():
    symbols_by_file = {
        "app/user.py": [
            {"symbol_id": "prod-mod", "name": "user", "qualified_name": "user", "kind": "module"},
            {"symbol_id": "prod-fn", "name": "save_user", "qualified_name": "save_user", "kind": "function"},
        ],
        "tests/test_user.py": [
            {"symbol_id": "test-mod", "name": "test_user", "qualified_name": "test_user", "kind": "module"},
            {
                "symbol_id": "test-fn",
                "name": "test_save_user",
                "qualified_name": "test_save_user",
                "kind": "function",
            },
        ],
    }
    edges = build_test_edges(symbols_by_file=symbols_by_file, uses_edges=[], call_edges=[])
    assert any(
        e["from_symbol_id"] == "test-fn" and e["to_symbol_id"] == "prod-fn" for e in edges
    )


def test_production_symbol_candidates():
    assert "save_user" in production_symbol_candidates("test_save_user")
    assert "User" in production_symbol_candidates("TestUser")


def test_precise_scip_json_edges(tmp_path: Path):
    symbols_by_file = {
        "a.py": [{"symbol_id": "a1", "name": "foo", "qualified_name": "foo", "kind": "function"}],
        "b.py": [{"symbol_id": "b1", "name": "bar", "qualified_name": "bar", "kind": "function"}],
    }
    refs = [
        {
            "from_path": "a.py",
            "from_symbol": "foo",
            "to_path": "b.py",
            "to_symbol": "bar",
            "edge_type": "calls",
            "confidence": 0.99,
        }
    ]
    edges = build_precise_edges(references=refs, symbols_by_file=symbols_by_file)
    assert len(edges) == 1
    assert edges[0]["to_symbol_id"] == "b1"
    assert edges[0]["confidence_label"] == "extracted"


def test_precise_scip_index_json_conversion(tmp_path: Path):
    scip_data = {
        "documents": [
            {
                "relative_path": "a.py",
                "occurrences": [
                    {"symbol": "local foo", "symbol_roles": 1, "range": [0, 0, 10, 0]},
                    {"symbol": "local bar", "symbol_roles": 1, "range": [5, 0, 5, 3]},
                    {"symbol": "local bar", "symbol_roles": 8, "range": [1, 0, 1, 3]},
                ],
            }
        ]
    }
    path = tmp_path / "index.scip.json"
    path.write_text(json.dumps(scip_data), encoding="utf-8")
    refs = load_precise_references(path)
    assert len(refs) == 1
    assert refs[0]["from_symbol"] == "foo"
    assert refs[0]["to_symbol"] == "bar"


def test_precise_scip_binary_conversion(tmp_path: Path):
    scip_pb2 = load_scip_pb2()
    index = scip_pb2.Index()
    doc = index.documents.add()
    doc.relative_path = "a.py"
    def_occ = doc.occurrences.add()
    def_occ.symbol = "local foo"
    def_occ.symbol_roles = 1
    def_occ.range.extend([0, 0, 10, 0])
    ref_occ = doc.occurrences.add()
    ref_occ.symbol = "local bar"
    ref_occ.symbol_roles = 8
    ref_occ.range.extend([1, 0, 1, 3])
    payload = index.SerializeToString()
    path = tmp_path / "index.scip"
    path.write_bytes(payload)
    refs = load_precise_references(path)
    assert len(refs) == 1
    assert refs[0]["from_symbol"] == "foo"
    assert refs[0]["to_symbol"] == "bar"
