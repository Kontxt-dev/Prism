"""Unit tests for fast directory scanner (Stage 1)."""
from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from app.indexer.scanner import MAX_FILE_SIZE, ScannedFile, scan_directory


@pytest.fixture
def sample_repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    (root / "src").mkdir()
    (root / "src" / "main.py").write_text("def hello():\n    return 1\n", encoding="utf-8")
    (root / "src" / "utils.ts").write_text("export const x = 1;\n", encoding="utf-8")
    (root / "node_modules").mkdir()
    (root / "node_modules" / "pkg.js").write_text("ignored", encoding="utf-8")
    (root / "README.md").write_text("# Demo", encoding="utf-8")
    (root / ".gitignore").write_text("node_modules/\n*.log\n", encoding="utf-8")
    (root / "debug.log").write_text("skip me", encoding="utf-8")
    return root


def test_scan_directory_collects_source_files(sample_repo: Path):
    results = scan_directory(str(sample_repo))
    paths = {f.path for f in results}

    assert "src/main.py" in paths
    assert "src/utils.ts" in paths
    assert "README.md" in paths
    assert "node_modules/pkg.js" not in paths
    assert "debug.log" not in paths


def test_scan_directory_detects_language_and_hash(sample_repo: Path):
    results = scan_directory(str(sample_repo))
    py = next(f for f in results if f.path == "src/main.py")

    assert py.language == "python"
    expected = hashlib.sha256((sample_repo / "src" / "main.py").read_bytes()).hexdigest()
    assert py.content_hash == expected


def test_scan_directory_skips_oversized_files(tmp_path: Path):
    root = tmp_path / "big"
    root.mkdir()
    big = root / "huge.py"
    big.write_bytes(b"x" * (MAX_FILE_SIZE + 1))

    results = scan_directory(str(root))
    assert results == []


def test_scan_directory_returns_empty_for_missing_path(tmp_path: Path):
    assert scan_directory(str(tmp_path / "missing")) == []


def test_scanned_file_dataclass():
    f = ScannedFile(path="a.py", language="python", content_hash="a" * 64)
    assert f.path == "a.py"
