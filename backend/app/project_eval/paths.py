"""Path helpers: vendor skip, posix normalize, secret exclusion. Not discovery."""

from __future__ import annotations

from pathlib import PurePosixPath

from app.intelligence.secret_gate import classify_path_for_secrets

VENDOR_DIR_COMPONENTS = frozenset(
    {
        "node_modules",
        ".venv",
        "venv",
        "vendor",
        "third_party",
        "third-party",
        "site-packages",
        "dist-packages",
        "bower_components",
        "jspm_packages",
        "__pycache__",
        ".git",
    }
)


def posix_path(path: str) -> str:
    return str(path or "").replace("\\", "/").lstrip("/")


def path_parts(path: str) -> list[str]:
    return [p for p in posix_path(path).split("/") if p]


def has_vendor_component(path: str) -> bool:
    return any(part in VENDOR_DIR_COMPONENTS for part in path_parts(path))


def is_secret_path(path: str) -> bool:
    decision = classify_path_for_secrets(posix_path(path))
    return decision.action == "deny"


def matches_prefix(path: str, prefixes: list[str] | None) -> bool:
    if not prefixes:
        return True
    normalized = posix_path(path)
    for prefix in prefixes:
        p = posix_path(prefix).rstrip("/")
        if not p:
            continue
        if normalized == p or normalized.startswith(p + "/"):
            return True
    return False


def basename(path: str) -> str:
    return PurePosixPath(posix_path(path)).name
