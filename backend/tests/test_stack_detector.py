"""Unit tests for stack inference from project layout."""
from __future__ import annotations

from collections import Counter

from app.indexer.stack_detector import detect_stack


def test_detect_stack_from_package_json_and_paths():
    paths = {
        "package.json",
        "frontend/app/page.tsx",
        "backend/app/main.py",
        "docker-compose.yml",
    }
    contents = {
        "package.json": b'{"dependencies": {"next": "14", "react": "18"}}',
        "backend/app/main.py": b"from fastapi import FastAPI\nimport asyncpg\n",
    }
    lang_counts = Counter({"python": 10, "typescript": 5})

    stack = detect_stack(paths, lang_counts, contents)

    assert stack.languages["python"] == 10
    assert "nextjs" in stack.frameworks or "react" in stack.frameworks
    assert "fastapi" in stack.frameworks
    assert "postgresql" in stack.databases
    assert "npm" in stack.package_managers
    assert stack.to_json()["inferred"] is True


def test_detect_monorepo_when_multiple_package_json():
    paths = {"apps/web/package.json", "apps/api/package.json", "apps/api/main.py"}
    stack = detect_stack(paths, Counter({"typescript": 2}), {})
    assert stack.monorepo is True
