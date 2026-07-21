"""Tests for graph clustering and analytics."""

from __future__ import annotations

from app.intelligence.analytics import build_networkx_graph, god_nodes
from app.intelligence.cluster import detect_communities
from app.intelligence.cross_file import (
    module_lookup_keys,
    parse_python_import,
    resolve_cross_file_calls,
    resolve_cross_file_uses,
)
from app.intelligence.embedder import build_embed_text
from app.intelligence.fts import normalize_fts_query
from app.intelligence.graph_build import build_cross_file_edges, build_file_payload
from app.intelligence.hashing import edge_id
from app.intelligence.parser import parse_file


def test_parse_python_extracts_symbols():
    source = """
import os

class UserService:
    def login(self):
        helper()

def helper():
    pass
"""
    parsed = parse_file("app/service.py", "python", source)
    assert any(s.name == "UserService" for s in parsed.symbols)
    assert any(s.name == "login" for s in parsed.symbols)
    assert len(parsed.calls) >= 1


def test_parse_python_nested_functions():
    source = """
def outer():
    def inner():
        pass
"""
    parsed = parse_file("nested.py", "python", source)
    names = {s.name for s in parsed.symbols}
    assert "outer" in names
    assert "inner" in names


def test_parse_js_arrow_functions():
    source = """
const handleClick = () => {
  doWork()
}
export const loadData = async () => {}
"""
    parsed = parse_file("ui.tsx", "typescript", source)
    names = {s.name for s in parsed.symbols}
    assert "handleClick" in names
    assert "loadData" in names


def test_build_file_payload_edges():
    parsed = parse_file(
        "m.py",
        "python",
        "def a():\n    b()\ndef b():\n    pass\n",
    )
    symbols, edges, _ = build_file_payload(project_id="proj", path="m.py", parsed=parsed)
    assert len(symbols) >= 2
    assert any(e["edge_type"] == "calls" for e in edges)


def test_parse_python_import():
    ref = parse_python_import("from models import User, Response")
    assert ref.module_stem == "models"
    assert "User" in ref.imported_names
    assert "Response" in ref.imported_names


def test_module_lookup_keys_full_path():
    keys = module_lookup_keys("app/models/user.py")
    assert "user" in keys
    assert "models.user" in keys
    assert "app.models.user" in keys


def test_cross_file_resolves_dotted_module_path():
    prod_symbols = [
        {
            "symbol_id": "sid-user",
            "name": "User",
            "qualified_name": "User",
            "kind": "class",
        }
    ]
    consumer_symbols = [
        {
            "symbol_id": "sid-svc",
            "name": "UserService",
            "qualified_name": "UserService",
            "kind": "class",
        }
    ]
    edges = resolve_cross_file_uses(
        project_id="proj",
        file_paths=["app/models/user.py", "app/service.py"],
        symbols_by_file={
            "app/models/user.py": prod_symbols,
            "app/service.py": consumer_symbols,
        },
        imports_by_file={
            "app/service.py": ["from app.models.user import User"],
        },
        symbol_id_fn=lambda *_: "",
        edge_id_fn=edge_id,
    )
    assert any(e["to_symbol_id"] == "sid-user" for e in edges)


def test_parse_python_import_with_alias():
    ref = parse_python_import("from utils import helper as h")
    assert "h" in ref.imported_names
    assert ref.import_aliases["h"] == "helper"


def test_parse_extracts_body_snippet():
    source = "def compute(x):\n    return x + 1\n"
    parsed = parse_file("calc.py", "python", source)
    func = next(s for s in parsed.symbols if s.name == "compute")
    assert func.body_snippet is not None
    assert "return" in func.body_snippet


def test_build_embed_text_includes_body_snippet():
    text = build_embed_text(
        qualified_name="UserService.login",
        signature="def login(self):",
        file_path="app/service.py",
        body_snippet="user = User()",
    )
    assert "app/service.py" in text
    assert "user = User()" in text


def test_cross_file_call_resolution_via_import():
    prod = [
        {
            "symbol_id": "auth",
            "name": "authenticate",
            "qualified_name": "User.authenticate",
            "kind": "method",
        }
    ]
    consumer = [
        {
            "symbol_id": "login",
            "name": "login",
            "qualified_name": "UserService.login",
            "kind": "method",
        }
    ]
    ambiguous = [
        {
            "edge_type": "calls",
            "from_symbol_id": "login",
            "to_qualified_name": "authenticate",
        }
    ]
    resolved = resolve_cross_file_calls(
        symbols_by_file={
            "app/models/user.py": prod,
            "app/service.py": consumer,
        },
        imports_by_file={
            "app/service.py": ["from app.models.user import User"],
        },
        edges=ambiguous,
        edge_id_fn=edge_id,
    )
    assert any(e["to_symbol_id"] == "auth" for e in resolved)


def test_build_test_edges_from_test_imports():
    prod = [{"symbol_id": "prod", "name": "UserService", "qualified_name": "UserService", "kind": "class"}]
    test = [{"symbol_id": "testfn", "name": "test_login", "qualified_name": "test_login", "kind": "function"}]
    edges = build_cross_file_edges(
        project_id="proj",
        symbols_by_file={
            "app/service.py": prod,
            "tests/test_service.py": test,
        },
        imports_by_file={
            "tests/test_service.py": ["from app.service import UserService"],
        },
    )
    assert any(e["edge_type"] == "uses" for e in edges)
    assert any(e["edge_type"] == "tests" for e in edges)


def test_normalize_fts_query_or_joins_tokens():
    query = normalize_fts_query("fix payment retry bug")
    assert "payment" in query
    assert " OR " in query


def test_detect_communities():
    communities = detect_communities(
        ["a", "b", "c", "d"],
        [("a", "b"), ("c", "d")],
    )
    assert len(communities) == 4
    assert communities["a"] == communities["b"]
    assert communities["c"] == communities["d"]


def test_god_nodes_ranking():
    symbols = [
        {"symbol_id": "hub", "qualified_name": "Hub", "name": "Hub", "kind": "class", "file_path": "a.py"},
        {"symbol_id": "leaf", "qualified_name": "Leaf", "name": "Leaf", "kind": "function", "file_path": "a.py"},
    ]
    edges = [
        {"from_symbol_id": "leaf", "to_symbol_id": "hub", "edge_type": "calls", "confidence_label": "inferred"},
        {"from_symbol_id": "hub", "to_symbol_id": "leaf", "edge_type": "uses", "confidence_label": "inferred"},
    ]
    g, meta = build_networkx_graph(symbols, edges)
    gods = god_nodes(g, meta, top_n=2)
    assert gods[0]["symbol_id"] == "hub"
