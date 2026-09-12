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
    "_next",
    "target",
    ".idea",
    ".cursor",
    "coverage",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
}

# Path segments / suffixes that must never be tree-sitter parsed (minified bundles).
SKIP_PARSE_PATH_MARKERS = (
    "/_next/",
    "\\_next\\",
    "/.next/",
    "\\.next\\",
    "/node_modules/",
    "\\node_modules\\",
    ".min.js",
    ".min.css",
    "/static/web/_next/",
)


def should_skip_parse_path(path: str) -> bool:
    """Return True for build artifacts / minified bundles that hang tree-sitter."""
    normalized = path.replace("\\", "/")
    lower = normalized.lower()
    if any(marker in lower for marker in ("/_next/", "/.next/", "/node_modules/")):
        return True
    if lower.endswith((".min.js", ".min.css", ".map")):
        return True
    # Next.js hashed chunk bundles
    if "/_next/static/chunks/" in lower or "/_next/static/css/" in lower:
        return True
    return False

MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_FILES = 50_000

# Canonical language map shared with the Go agent scanner.
LANGUAGE_EXTENSIONS: dict[str, str] = {
    ".py": "python",
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".mts": "typescript",
    ".cts": "typescript",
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
    # Document / config (Tier D — inventory + chunked, not tree-sitter structural)
    ".md": "markdown",
    ".rst": "restructuredtext",
    ".txt": "text",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".json": "json",
    ".toml": "toml",
    ".xml": "xml",
    ".sql": "sql",
    ".sh": "shell",
    ".bash": "shell",
    ".zsh": "shell",
    ".tf": "terraform",
    ".proto": "protobuf",
    ".graphql": "graphql",
    ".gql": "graphql",
    ".ini": "ini",
    ".cfg": "ini",
    ".properties": "ini",
    ".gradle": "gradle",
    ".html": "html",
    ".htm": "html",
    ".css": "css",
    ".scss": "css",
    ".sass": "css",
    ".less": "css",
    ".vue": "vue",
    ".svelte": "svelte",
    ".astro": "astro",
    # Real secrets are hard-denied by secret_gate; examples go through redaction.
}

# Basename → language for extensionless / special config files.
DOCUMENT_BASENAMES: dict[str, str] = {
    "dockerfile": "dockerfile",
    "makefile": "makefile",
    "cmakelists.txt": "cmake",
    "go.mod": "gomod",
    "go.sum": "gomod",
    "go.work": "gomod",
    "go.work.sum": "gomod",
    "pipfile": "toml",
    "gemfile": "text",
    "rakefile": "text",
    "procfile": "text",
    "docker-compose.yml": "yaml",
    "docker-compose.yaml": "yaml",
    "compose.yml": "yaml",
    "compose.yaml": "yaml",
    # Do not index live secret files via basename map. .env.example is handled
    # by secret_gate (redact). Real .env* files are denied.
    "pyproject.toml": "toml",
    "cargo.toml": "toml",
    "package.json": "json",
    "tsconfig.json": "json",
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
    truncated: bool = False
    scanned_total: int = 0
    excluded_secrets: int = 0
    oversized: int = 0
    failed: int = 0


def _load_gitignore_patterns(root: Path) -> list[tuple[str, pathspec.PathSpec]]:
    """Load root and nested .gitignore files as (directory_prefix, PathSpec)."""
    specs: list[tuple[str, pathspec.PathSpec]] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in DEFAULT_IGNORE_DIRS]
        if ".gitignore" not in filenames:
            continue
        gitignore = Path(dirpath) / ".gitignore"
        try:
            lines = gitignore.read_text(encoding="utf-8", errors="ignore").splitlines()
            spec = pathspec.PathSpec.from_lines("gitwildmatch", lines)
        except OSError:
            continue
        rel_dir = Path(dirpath).relative_to(root).as_posix()
        prefix = "" if rel_dir == "." else rel_dir
        specs.append((prefix, spec))
    return specs


def _is_ignored(rel_path: str, specs: list[tuple[str, pathspec.PathSpec]]) -> bool:
    for prefix, spec in specs:
        if prefix:
            if rel_path == prefix or rel_path.startswith(prefix + "/"):
                local = rel_path[len(prefix) :].lstrip("/")
            else:
                continue
        else:
            local = rel_path
        if spec.match_file(local) or spec.match_file(rel_path):
            return True
    return False


def detect_language(path: str) -> str | None:
    normalized = path.replace("\\", "/")
    base = Path(normalized).name.lower()
    if base in DOCUMENT_BASENAMES:
        return DOCUMENT_BASENAMES[base]
    # Live dotenv files are not indexable languages; secret_gate denies them.
    if base.startswith(".env.") and base.endswith((".example", ".sample", ".template", ".dist")):
        return "dotenv"
    if base.startswith("dockerfile"):
        return "dockerfile"
    return LANGUAGE_EXTENSIONS.get(Path(normalized).suffix.lower())


def scan_directory(root_path: str | Path, *, content_hasher) -> ScanResult:
    root = Path(root_path).resolve()
    if not root.is_dir():
        msg = f"Not a directory: {root}"
        raise ValueError(msg)

    specs = _load_gitignore_patterns(root)
    # Also honor .cursorignore / .prismignore at root when present.
    for extra in (".cursorignore", ".prismignore"):
        ignore_file = root / extra
        if ignore_file.is_file():
            try:
                lines = ignore_file.read_text(encoding="utf-8", errors="ignore").splitlines()
                specs.append(("", pathspec.PathSpec.from_lines("gitwildmatch", lines)))
            except OSError:
                pass

    files: list[ScannedFile] = []
    skipped = 0
    excluded_secrets = 0
    oversized = 0
    failed = 0
    truncated = False
    scanned_total = 0

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in DEFAULT_IGNORE_DIRS]

        rel_dir = Path(dirpath).relative_to(root).as_posix()
        if rel_dir == ".":
            rel_dir = ""

        # Prune ignored directories early.
        kept: list[str] = []
        for d in dirnames:
            rel = f"{rel_dir}/{d}" if rel_dir else d
            if _is_ignored(rel + "/", specs) or _is_ignored(rel, specs):
                skipped += 1
                continue
            kept.append(d)
        dirnames[:] = kept

        for filename in filenames:
            if filename in {".gitignore", ".cursorignore", ".prismignore"}:
                continue
            scanned_total += 1
            if len(files) >= MAX_FILES:
                truncated = True
                skipped += 1
                continue

            rel_path = f"{rel_dir}/{filename}" if rel_dir else filename
            if _is_ignored(rel_path, specs):
                skipped += 1
                continue

            from app.intelligence.secret_gate import classify_path_for_secrets

            secret_decision = classify_path_for_secrets(rel_path)
            if secret_decision.action == "deny":
                excluded_secrets += 1
                skipped += 1
                continue

            abs_path = Path(dirpath) / filename
            try:
                size = abs_path.stat().st_size
            except OSError:
                failed += 1
                skipped += 1
                continue

            if size > MAX_FILE_BYTES:
                oversized += 1
                skipped += 1
                continue

            language = detect_language(rel_path)
            if language is None:
                skipped += 1
                continue

            try:
                content_hash = content_hasher(abs_path)
            except OSError:
                failed += 1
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

    return ScanResult(
        root=str(root),
        files=files,
        skipped=skipped,
        truncated=truncated,
        scanned_total=scanned_total,
        excluded_secrets=excluded_secrets,
        oversized=oversized,
        failed=failed,
    )
