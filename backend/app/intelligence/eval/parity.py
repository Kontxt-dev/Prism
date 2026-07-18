"""Agent (Go) vs backend (Python) scanner policy parity checks."""

from __future__ import annotations

import os
import re
from pathlib import Path

from app.intelligence.scanner import DEFAULT_IGNORE_DIRS, LANGUAGE_EXTENSIONS


def default_go_scanner_path() -> Path:
    env = os.getenv("PRISM_GO_SCANNER_PATH")
    candidates: list[Path] = []
    if env:
        candidates.append(Path(env))
    here = Path(__file__).resolve()
    # Local checkout: <repo>/backend/app/intelligence/eval/parity.py → parents[4] = repo
    candidates.append(here.parents[4] / "agent" / "internal" / "scanner" / "scanner.go")
    # Docker backend image: /app/app/... → try sibling /workspace mount
    candidates.append(here.parents[3].parent / "agent" / "internal" / "scanner" / "scanner.go")
    candidates.append(Path("/workspace/agent/internal/scanner/scanner.go"))
    for path in candidates:
        if path.is_file():
            return path
    raise FileNotFoundError(
        "Go scanner source not found; set PRISM_GO_SCANNER_PATH or mount the repo at /workspace"
    )


def extract_go_language_map(source: str) -> dict[str, str]:
    """Parse languageExtensions map literals from Go scanner source."""
    match = re.search(
        r"var languageExtensions\s*=\s*map\[string\]string\{(.*?)\n\}",
        source,
        re.DOTALL,
    )
    if not match:
        return {}
    body = match.group(1)
    return {
        ext: lang
        for ext, lang in re.findall(r'"(\.[^"]+)"\s*:\s*"([^"]+)"', body)
    }


def extract_go_ignore_dirs(source: str) -> set[str]:
    match = re.search(
        r"var defaultIgnoreDirs\s*=\s*map\[string\]struct\{\}\{(.*?)\n\}",
        source,
        re.DOTALL,
    )
    if not match:
        return set()
    body = match.group(1)
    return set(re.findall(r'"([^"]+)"\s*:', body))


def language_map_parity(*, go_path: Path | None = None) -> dict[str, object]:
    path = go_path or default_go_scanner_path()
    source = path.read_text(encoding="utf-8")
    go_map = extract_go_language_map(source)
    py_map = dict(LANGUAGE_EXTENSIONS)
    only_go = sorted(set(go_map) - set(py_map))
    only_py = sorted(set(py_map) - set(go_map))
    mismatched = sorted(
        ext for ext in set(go_map) & set(py_map) if go_map[ext] != py_map[ext]
    )
    return {
        "ok": not only_go and not only_py and not mismatched,
        "only_go": only_go,
        "only_python": only_py,
        "mismatched": mismatched,
        "go_count": len(go_map),
        "python_count": len(py_map),
        "go_path": str(path),
    }


def ignore_dirs_parity(*, go_path: Path | None = None) -> dict[str, object]:
    path = go_path or default_go_scanner_path()
    source = path.read_text(encoding="utf-8")
    go_dirs = extract_go_ignore_dirs(source)
    py_dirs = set(DEFAULT_IGNORE_DIRS)
    only_go = sorted(go_dirs - py_dirs)
    only_py = sorted(py_dirs - go_dirs)
    return {
        "ok": not only_go and not only_py,
        "only_go": only_go,
        "only_python": only_py,
        "go_count": len(go_dirs),
        "python_count": len(py_dirs),
        "go_path": str(path),
    }
