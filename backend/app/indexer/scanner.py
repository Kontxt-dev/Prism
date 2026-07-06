"""Fast directory scanner — no tree-sitter, no LLM.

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

# Directories to skip
_IGNORE_DIRS = {
    ".git", ".hg", ".svn", "__pycache__", ".pytest_cache", ".mypy_cache",
    "node_modules", ".venv", "venv", "env", ".env", "dist", "build",
    ".next", ".nuxt", ".output", "coverage", ".nyc_output", "htmlcov",
    "target", "bin", "obj", ".idea", ".vscode", ".DS_Store",
}

# Extensions → language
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

MAX_FILE_SIZE = 512 * 1024  # 512 KB — skip very large files


@dataclass
class ScannedFile:
    path: str           # relative to root_path
    language: str | None
    content_hash: str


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

    results: list[ScannedFile] = []

    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        # Prune ignored dirs in-place
        dirnames[:] = [d for d in dirnames if d not in _IGNORE_DIRS and not d.startswith(".")]

        for filename in filenames:
            abs_path = os.path.join(dirpath, filename)

            try:
                size = os.path.getsize(abs_path)
            except OSError:
                continue

            if size > MAX_FILE_SIZE:
                continue

            ext = pathlib.Path(filename).suffix.lower()
            language = _EXT_LANG.get(ext)

            # Skip non-text binary files that aren't in our known list
            if language is None:
                mime, _ = mimetypes.guess_type(filename)
                if mime and not mime.startswith("text/"):
                    continue

            try:
                content_hash = _sha256_file(abs_path)
            except (OSError, PermissionError):
                continue

            rel_path = os.path.relpath(abs_path, root_path)
            results.append(ScannedFile(path=rel_path, language=language, content_hash=content_hash))

    return results
