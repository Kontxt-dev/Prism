"""Classify source files as production / test / vendor / generated."""

from __future__ import annotations

import re

from app.intelligence.test_paths import is_test_file

_VENDOR_RE = re.compile(
    r"(^|/)("
    r"node_modules|vendor|third[_-]?party|external|"
    r"\.venv|venv|site-packages|dist-packages|"
    r"bower_components|jspm_packages"
    r")(/|$)",
    re.IGNORECASE,
)

_GENERATED_PATH_RE = re.compile(
    r"(^|/)("
    r"generated|gen|__generated__|_generated|"
    r"\.pb\.go|\.pb\.cc|\.pb\.h|"
    r"autogen|auto[_-]?generated"
    r")(/|$)",
    re.IGNORECASE,
)

_GENERATED_NAME_RE = re.compile(
    r"("
    r"\.generated\.|"
    r"_generated\."
    r"|_pb2\.py$"
    r"|\.g\.dart$"
    r"|_grpc\.py$"
    r")",
    re.IGNORECASE,
)


def classify_file(path: str) -> str:
    """Return file_class: production | test | vendor | generated | document | config."""
    normalized = path.replace("\\", "/")
    if _VENDOR_RE.search(normalized):
        return "vendor"
    if _GENERATED_PATH_RE.search(normalized) or _GENERATED_NAME_RE.search(normalized):
        return "generated"
    if is_test_file(normalized):
        return "test"
    lower = normalized.lower()
    base = lower.rsplit("/", 1)[-1]
    if base in {
        "dockerfile",
        "makefile",
        "cmakelists.txt",
        "docker-compose.yml",
        "docker-compose.yaml",
        "compose.yml",
        "compose.yaml",
        "pyproject.toml",
        "package.json",
        "tsconfig.json",
        "cargo.toml",
        "go.mod",
        "go.sum",
        "go.work",
        "go.work.sum",
        "pipfile",
        "gemfile",
        "rakefile",
        "procfile",
        "tox.ini",
        "setup.cfg",
    } or base.startswith(".env") or base.startswith("dockerfile"):
        return "config"
    if any(
        lower.endswith(ext)
        for ext in (
            ".md",
            ".rst",
            ".txt",
            ".yaml",
            ".yml",
            ".json",
            ".toml",
            ".xml",
            ".sql",
            ".sh",
            ".bash",
            ".tf",
            ".proto",
            ".graphql",
            ".gql",
            ".env",
        )
    ):
        # Treat config-ish formats as config when under config/deploy paths.
        if any(seg in lower for seg in ("/config/", "/configs/", "/deploy/", "/infra/", "/.github/")):
            return "config"
        if lower.endswith((".md", ".rst", ".txt")):
            return "document"
        return "config"
    return "production"
