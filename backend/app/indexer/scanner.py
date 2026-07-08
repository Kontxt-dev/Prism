"""Fast directory scanner — respects .gitignore via pathspec.

Walk the root_path, collect files, detect language, compute content hash.
Runs in a background thread via asyncio.to_thread so it doesn't block the
event loop.
"""
from __future__ import annotations

import hashlib
import mimetypes
import os
import pathlib
from dataclasses import dataclass

# Fallback dirs to skip when no .gitignore is present
_IGNORE_DIRS = {
    ".git", ".hg", ".svn", "__pycache__", ".pytest_cache", ".mypy_cache",
    "node_modules", ".venv", "venv", "env", "dist", "build",
    ".next", ".nuxt", ".output", "coverage", ".nyc_output", "htmlcov",
    "target", "bin", "obj", ".idea", ".vscode", ".DS_Store",
}

_EXT_LANG: dict[str, str] = {
    ".py": "python", ".pyi": "python",
    ".js": "javascript", ".mjs": "javascript", ".cjs": "javascript",
    ".ts": "typescript", ".tsx": "typescript", ".jsx": "javascript",
    ".go": "go",
    ".rs": "rust",
    ".java": "java",
    ".kt": "kotlin",
    ".swift": "swift",
    ".c": "c", ".h": "c",
    ".cpp": "cpp", ".cc": "cpp", ".cxx": "cpp", ".hpp": "cpp",
    ".cs": "csharp",
    ".rb": "ruby",
    ".php": "php",
    ".sh": "shell", ".bash": "shell", ".zsh": "shell",
    ".yaml": "yaml", ".yml": "yaml",
    ".json": "json",
    ".toml": "toml",
    ".md": "markdown", ".mdx": "markdown",
    ".sql": "sql",
    ".html": "html", ".htm": "html",
    ".css": "css", ".scss": "css", ".sass": "css",
    ".tf": "terraform", ".tfvars": "terraform",
    ".dockerfile": "dockerfile",
}

MAX_FILE_SIZE = 2 * 1024 * 1024  # 2 MB


@dataclass
class ScannedFile:
    path: str
    language: str | None
    content_hash: str


def _load_gitignore_spec(root: pathlib.Path):
    """Load .gitignore patterns from the project root."""
    try:
        import pathspec
    except ImportError:
        return None

    patterns: list[str] = []
    gitignore = root / ".gitignore"
    if gitignore.exists():
        patterns.extend(
            line.strip()
            for line in gitignore.read_text(encoding="utf-8", errors="ignore").splitlines()
            if line.strip() and not line.startswith("#")
        )

    if not patterns:
        return None
    return pathspec.PathSpec.from_lines("gitwildmatch", patterns)


def _sha256_file(abs_path: str) -> str:
    h = hashlib.sha256()
    with open(abs_path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def scan_directory(root_path: str) -> list[ScannedFile]:
    """Synchronous scan — call via asyncio.to_thread."""
    root = pathlib.Path(root_path)
    if not root.exists() or not root.is_dir():
        return []

    gitignore_spec = _load_gitignore_spec(root)
    results: list[ScannedFile] = []

    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        rel_dir = os.path.relpath(dirpath, root_path)
        if rel_dir == ".":
            rel_dir = ""

        # Prune ignored dirs
        pruned = []
        for d in dirnames:
            if d in _IGNORE_DIRS:
                continue
            if d.startswith(".") and d not in (".github",):
                continue
            if gitignore_spec:
                check_path = f"{rel_dir}/{d}" if rel_dir else d
                if gitignore_spec.match_file(check_path):
                    continue
            pruned.append(d)
        dirnames[:] = pruned

        for filename in filenames:
            rel_path = os.path.join(rel_dir, filename) if rel_dir else filename
            rel_path = rel_path.replace("\\", "/")

            if gitignore_spec and gitignore_spec.match_file(rel_path):
                continue

            abs_path = os.path.join(dirpath, filename)

            try:
                size = os.path.getsize(abs_path)
            except OSError:
                continue

            if size > MAX_FILE_SIZE:
                continue

            ext = pathlib.Path(filename).suffix.lower()
            language = _EXT_LANG.get(ext)

            if language is None:
                mime, _ = mimetypes.guess_type(filename)
                if mime and not mime.startswith("text/"):
                    continue

            try:
                content_hash = _sha256_file(abs_path)
            except (OSError, PermissionError):
                continue

            results.append(ScannedFile(path=rel_path, language=language, content_hash=content_hash))

    return results
