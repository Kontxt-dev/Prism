"""Tests for graph clustering and analytics."""

from __future__ import annotations

from app.intelligence.analytics import build_networkx_graph, god_nodes
from app.intelligence.cluster import detect_communities
from app.intelligence.cross_file import parse_python_import
from app.intelligence.graph_build import build_file_payload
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
