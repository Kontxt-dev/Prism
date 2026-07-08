"""Unit tests for structural parsing (Stage 2)."""
from __future__ import annotations

from app.indexer.structural_parser import classify_domain, parse_file, symbols_to_json, imports_to_json


def test_classify_domain_from_path():
    assert classify_domain("backend/app/api/routes/auth.py") == "api"
    assert classify_domain("frontend/components/ui/button.tsx") == "frontend"
    assert classify_domain("tests/test_auth.py") == "test"


def test_parse_python_file_extracts_symbols_and_imports():
    content = b"""
import os
from app.config import settings

def greet(name: str) -> str:
    return name

class Handler:
    def run(self):
        pass
"""
    result = parse_file("app/handler.py", "python", content, all_paths={"app/handler.py", "app/config.py"})

    assert result.language == "python"
    names = {s.name for s in result.symbols}
    assert "greet" in names
    assert "Handler" in names
    assert any(i.module == "os" for i in result.imports)
    assert any("config" in i.module for i in result.imports)


def test_symbols_and_imports_json_serializable():
    content = b"import os\n\ndef foo():\n    pass\n"
    result = parse_file("foo.py", "python", content)
    sym_json = symbols_to_json(result.symbols)
    imp_json = imports_to_json(result.imports)
    assert sym_json is not None and "symbols" in sym_json
    assert imp_json is not None and "imports" in imp_json
