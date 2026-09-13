from app.project_eval.diff import (
    filter_prefixes,
    neighbor_paths,
    overlay_changed_paths,
    require_diff_source,
    resolve_base_ref,
)
from app.core.exceptions import ConflictError, ValidationError
import pytest


def test_overlay_vs_parent_hashes():
    overlay = {"a.py": "1", "b.py": "2"}
    parent = {"a.py": "1", "b.py": "old", "c.py": "3"}
    changed = overlay_changed_paths(overlay_hashes=overlay, parent_hashes=parent)
    assert "b.py" in changed
    assert "c.py" in changed
    assert "a.py" not in changed


def test_vendor_skipped():
    overlay = {"node_modules/x.js": "1", "src/a.py": "2"}
    parent = {"node_modules/x.js": "0", "src/a.py": "0"}
    changed = overlay_changed_paths(overlay_hashes=overlay, parent_hashes=parent)
    assert changed == ["src/a.py"]


def test_neighbor_cap():
    symbols = [
        {"symbol_id": "s1", "qualified_name": "a", "file_path": "a.py"},
        {"symbol_id": "s2", "qualified_name": "b", "file_path": "b.py"},
        {"symbol_id": "s3", "qualified_name": "c", "file_path": "c.py"},
    ]
    edges = [
        {"edge_type": "CALLS", "from_symbol_id": "s1", "to_symbol_id": "s2"},
        {"edge_type": "CALLS", "from_symbol_id": "s1", "to_symbol_id": "s3"},
    ]
    n = neighbor_paths(seed_paths=["a.py"], edges=edges, symbols=symbols, cap=1)
    assert len(n) == 1


def test_neighbor_lowercase_graph_edge_types():
    symbols = [
        {"symbol_id": "s1", "qualified_name": "a", "file_path": "a.py"},
        {"symbol_id": "s2", "qualified_name": "b", "file_path": "b.py"},
    ]
    edges = [
        {"edge_type": "calls", "from_symbol_id": "s1", "to_symbol_id": "s2"},
    ]
    n = neighbor_paths(seed_paths=["a.py"], edges=edges, symbols=symbols, cap=5)
    assert n == ["b.py"]


def test_path_prefixes():
    assert filter_prefixes(["app/a.py", "lib/b.py"], ["app"]) == ["app/a.py"]


def test_empty_diff_helper():
    changed = overlay_changed_paths(overlay_hashes={"a.py": "1"}, parent_hashes={"a.py": "1"})
    assert changed == []


def test_base_ref_order():
    assert resolve_base_ref(requested=None, github_default_branch="develop", origin_head="main") == "develop"
    assert resolve_base_ref(requested=None, github_default_branch=None, origin_head="trunk") == "trunk"
    assert resolve_base_ref(requested=None, github_default_branch=None, origin_head=None) == "main"


def test_require_diff_source():
    require_diff_source(overlay_ready=True, agent_connected=False, github_clone=False, head_ref=None)
    with pytest.raises(ValidationError):
        require_diff_source(
            overlay_ready=False, agent_connected=False, github_clone=True, head_ref=None
        )
    with pytest.raises(ConflictError):
        require_diff_source(
            overlay_ready=False, agent_connected=False, github_clone=False, head_ref=None
        )
