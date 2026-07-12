from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import pathspec

DEFAULT_IGNORE_DIRS = {
    ".git",
    ".hg",
    ".svn",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    "dist",
    "build",
    ".next",
    "target",
    ".idea",
    ".cursor",
    "coverage",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
}

MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_FILES = 50_000

LANGUAGE_EXTENSIONS: dict[str, str] = {
    ".py": "python",
    ".js": "javascript",
    ".jsx": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".go": "go",
    ".rs": "rust",
    ".java": "java",
    ".rb": "ruby",
    ".php": "php",
    ".c": "c",
    ".cpp": "cpp",
    ".cc": "cpp",
    ".h": "c",
    ".hpp": "cpp",
    ".cs": "csharp",
    ".kt": "kotlin",
    ".kts": "kotlin",
    ".scala": "scala",
    ".swift": "swift",
}


@dataclass(frozen=True)
class ScannedFile:
    path: str
    absolute_path: Path
    content_hash: str
    language: str | None
    size_bytes: int


@dataclass
class ScanResult:
    root: str
    files: list[ScannedFile] = field(default_factory=list)
    skipped: int = 0


def _load_gitignore(root: Path) -> pathspec.PathSpec | None:
    gitignore = root / ".gitignore"
    if not gitignore.is_file():
        return None
    try:
        lines = gitignore.read_text(encoding="utf-8", errors="ignore").splitlines()
        return pathspec.PathSpec.from_lines("gitwildmatch", lines)
    except OSError:
        return None


def detect_language(path: str) -> str | None:
    return LANGUAGE_EXTENSIONS.get(Path(path).suffix.lower())


def scan_directory(root_path: str | Path, *, content_hasher) -> ScanResult:
    root = Path(root_path).resolve()
    if not root.is_dir():
        msg = f"Not a directory: {root}"
        raise ValueError(msg)

    spec = _load_gitignore(root)
    files: list[ScannedFile] = []
    skipped = 0

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in DEFAULT_IGNORE_DIRS]

        rel_dir = Path(dirpath).relative_to(root).as_posix()
        if rel_dir == ".":
            rel_dir = ""

        for filename in filenames:
            if len(files) >= MAX_FILES:
                skipped += 1
                continue

            rel_path = f"{rel_dir}/{filename}" if rel_dir else filename
            if spec and spec.match_file(rel_path):
                skipped += 1
                continue

            abs_path = Path(dirpath) / filename
            try:
                size = abs_path.stat().st_size
            except OSError:
                skipped += 1
                continue

            if size > MAX_FILE_BYTES:
                skipped += 1
                continue

            language = detect_language(rel_path)
            if language is None:
                skipped += 1
                continue

            try:
                content_hash = content_hasher(abs_path)
            except OSError:
                skipped += 1
                continue

            files.append(
                ScannedFile(
                    path=rel_path,
                    absolute_path=abs_path,
                    content_hash=content_hash,
                    language=language,
                    size_bytes=size,
                )
            )

    return ScanResult(root=str(root), files=files, skipped=skipped)
