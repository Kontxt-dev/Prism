"""Unit tests for import path resolution (dependency graph)."""
from __future__ import annotations

from app.indexer.import_resolver import build_path_index, resolve_import


def test_build_path_index_maps_stems_and_modules():
    paths = {"src/app/main.py", "src/app/utils.py", "tests/test_app.py"}
    idx = build_path_index(paths)

    assert idx["src/app/main.py"] == "src/app/main.py"
    assert idx["main"] == "src/app/main.py"
    assert idx["src.app.main"] == "src/app/main.py"


def test_resolve_relative_python_import_same_directory():
    all_paths = {"pkg/sub/helper.py", "pkg/sub/mod.py"}
    idx = build_path_index(all_paths)

    # Same-directory sibling: from . import mod style resolves via basename fallback
    resolved = resolve_import("mod", "pkg/sub/helper.py", "python", idx, all_paths)
    assert resolved == "pkg/sub/mod.py"


def test_resolve_absolute_import_by_basename():
    all_paths = {"backend/app/main.py", "backend/app/config.py"}
    idx = build_path_index(all_paths)

    resolved = resolve_import("app.config", "backend/app/main.py", "python", idx, all_paths)
    assert resolved == "backend/app/config.py"


def test_resolve_import_returns_none_for_unknown():
    all_paths = {"main.py"}
    idx = build_path_index(all_paths)
    assert resolve_import("nonexistent.module", "main.py", "python", idx, all_paths) is None
