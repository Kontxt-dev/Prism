"""Normalize filesystem paths for cross-platform comparison."""

from __future__ import annotations

import os


def normalize_host_path(path: str) -> str:
    """Lowercase, forward slashes, no trailing slash (except drive root)."""
    if not path:
        return ""
    p = path.replace("\\", "/").strip()
    while "//" in p:
        p = p.replace("//", "/")
    if len(p) > 1 and p.endswith("/"):
        p = p.rstrip("/")
    return p.lower()


def paths_match(a: str, b: str) -> bool:
    """True when two host paths refer to the same directory."""
    na = normalize_host_path(a)
    nb = normalize_host_path(b)
    if na == nb:
        return True
    # Windows: compare after resolving . and ..
    try:
        return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))
    except (TypeError, ValueError):
        return False
