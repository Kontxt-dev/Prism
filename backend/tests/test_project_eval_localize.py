from app.project_eval.candidates import extract_candidates
from app.project_eval.localize import hop_neighbor_paths, localize


def test_changed_symbol_without_catch():
    src = "def add(a, b):\n    return a + b\n"
    cands = extract_candidates("math.py", src, language="python", changed=True)
    assert any(c.kind == "changed_symbol" for c in cands)
    assert not any(c.kind == "error_handler" for c in cands)


def test_skeleton_not_full_body_for_unselected():
    src = ("def a():\n    return 1\n\n" + "def b():\n    x = 1\n" + ("    x += 1\n" * 80))
    symbols = [
        {
            "qualified_name": "a",
            "file_path": "big.py",
            "kind": "function",
            "start_line": 1,
            "end_line": 2,
            "signature": "def a()",
        },
        {
            "qualified_name": "b",
            "file_path": "big.py",
            "kind": "function",
            "start_line": 4,
            "end_line": 90,
            "signature": "def b()",
        },
    ]
    cands = extract_candidates("big.py", src, language="python", changed=True)
    loc = localize(
        file_paths=["big.py"],
        symbols=symbols,
        candidates=[c for c in cands if c.symbol_qname == "a" or c.kind == "changed_symbol"][:1],
        source_by_path={"big.py": src},
        max_suspects=1,
        hunks_by_path={"big.py": [(1, 2)]},
    )
    assert loc.files[0].skeleton
    assert "a" in loc.files[0].full_symbols
    assert "b" not in loc.files[0].full_symbols
    assert loc.files[0].body_windows.get("b") is None


def test_hop_neighbor_from_relative_import():
    src = "from .helper import ignore\n"
    hops = hop_neighbor_paths(
        ["pkg/mod.py"],
        {"pkg/mod.py": src},
        ["pkg/mod.py", "pkg/helper.py", "pkg/other.py"],
        cap=10,
    )
    assert "pkg/helper.py" in hops


def test_pack_includes_window_without_qname():
    from app.project_eval.localize import pack_candidate_context
    from app.project_eval.schemas import Candidate

    src = "try:\n    x()\nexcept Exception:\n    pass\n"
    cands = extract_candidates("a.py", src, language="python", changed=False)
    handlers = [c for c in cands if c.kind == "error_handler"]
    assert handlers
    loc = localize(
        file_paths=["a.py"],
        symbols=[],
        candidates=handlers[:1],
        source_by_path={"a.py": src},
        max_suspects=1,
    )
    packed = pack_candidate_context(handlers[0], loc)
    assert "window:" in packed
    assert "except Exception" in packed


def test_rank_entire_project_prefers_missing_tests():
    from app.project_eval.localize import rank_entire_project_paths

    ranked = rank_entire_project_paths(
        file_paths=["lib.py", "util.py"],
        symbols=[
            {"symbol_id": "s1", "kind": "function", "file_path": "lib.py", "qualified_name": "f"},
            {"symbol_id": "s2", "kind": "function", "file_path": "util.py", "qualified_name": "g"},
        ],
        edges=[{"edge_type": "tests", "from_symbol_id": "t1", "to_symbol_id": "s2"}],
        insights={"god_nodes": [{"file_path": "lib.py"}]},
        cap=2,
    )
    assert ranked[0] == "lib.py"


def test_line_ranges_to_bytes_covers_hunk():
    from app.project_eval.sources import line_ranges_to_bytes

    src = "a=1\nb=2\nc=3\n"
    spans = line_ranges_to_bytes(src, [(2, 2)])
    assert spans
    start, end = spans[0]
    assert src.encode()[start:end].startswith(b"b=2")
