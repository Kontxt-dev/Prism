"""Unit tests for import edge graph construction."""
from __future__ import annotations

from app.indexer.graph_builder import build_edges_batch, build_edges_for_file
from app.indexer.structural_parser import ImportRef, ParseResult


def test_build_edges_for_file_resolves_imports():
    all_paths = {"a.py", "b.py"}
    pr = ParseResult(
        path="a.py",
        language="python",
        imports=[ImportRef(module="b", line=1)],
    )
    edges = build_edges_for_file(pr, all_paths)
    assert len(edges) == 1
    assert edges[0].from_path == "a.py"
    assert edges[0].to_path == "b.py"
    assert edges[0].edge_type == "import"


def test_build_edges_skips_self_and_unresolved():
    all_paths = {"solo.py"}
    pr = ParseResult(
        path="solo.py",
        language="python",
        imports=[
            ImportRef(module="solo", line=1),
            ImportRef(module="missing", line=2),
        ],
    )
    edges = build_edges_for_file(pr, all_paths)
    assert edges == []


def test_build_edges_batch_deduplicates():
    results = [
        ParseResult(path="a.py", language="python", imports=[ImportRef(module="b", line=1)]),
        ParseResult(path="c.py", language="python", imports=[ImportRef(module="b", line=3)]),
    ]
    all_paths = {"a.py", "b.py", "c.py"}
    edges = build_edges_batch(results, all_paths)
    assert len(edges) == 2
    targets = {e.to_path for e in edges}
    assert targets == {"b.py"}
