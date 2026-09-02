"""Shared test-file detection and production↔test path heuristics."""

from __future__ import annotations

import re
from pathlib import Path

_TEST_PATH_RE = re.compile(
    r"(^|/)(tests?|__tests__|spec|__specs__)(/|$)|_test\.|_spec\.|\.test\.|\.spec\.",
    re.IGNORECASE,
)


def is_test_file(path: str) -> bool:
    normalized = path.replace("\\", "/")
    if _TEST_PATH_RE.search(normalized):
        return True
    name = Path(normalized).name.lower()
    if name.startswith("test_") or "_test." in name:
        return True
    lowered = normalized.lower()
    return (
        lowered.startswith("test")
        or lowered.startswith("tests/")
        or "/tests/" in lowered
        or lowered.endswith("_test.py")
    )


def guess_mirror_test_paths(prod_path: str) -> list[str]:
    """Return likely test file paths for a production source file."""
    normalized = prod_path.replace("\\", "/")
    path = Path(normalized)
    stem = path.stem
    suffix = path.suffix
    parent_parts = list(path.parent.parts) if path.parent.parts else []

    candidates: list[str] = []

    def add(*parts: str) -> None:
        candidate = "/".join(parts)
        if candidate and candidate != normalized:
            candidates.append(candidate)

    # Same directory mirrors
    add(str(path.parent / f"test_{stem}{suffix}") if str(path.parent) != "." else f"test_{stem}{suffix}")
    add(str(path.parent / f"{stem}_test{suffix}") if str(path.parent) != "." else f"{stem}_test{suffix}")

    # tests/ subtree mirrors
    if parent_parts:
        add("tests", *parent_parts, f"test_{stem}{suffix}")
        add("tests", *parent_parts, f"{stem}_test{suffix}")
        add("tests", *parent_parts, stem + suffix)
        add("test", *parent_parts, f"test_{stem}{suffix}")
    else:
        add("tests", f"test_{stem}{suffix}")
        add("tests", f"{stem}_test{suffix}")
        add("tests", stem + suffix)

    # __tests__ for JS/TS
    if suffix in {".ts", ".tsx", ".js", ".jsx"}:
        if parent_parts:
            add(*parent_parts, "__tests__", stem + suffix)
            add(*parent_parts, f"{stem}.test{suffix}")
            add(*parent_parts, f"{stem}.spec{suffix}")
        else:
            add("__tests__", stem + suffix)
            add(f"{stem}.test{suffix}")
            add(f"{stem}.spec{suffix}")

    return list(dict.fromkeys(candidates))


def production_symbol_candidates(test_symbol_name: str) -> list[str]:
    """Guess production symbol names that a test function/class likely covers."""
    name = test_symbol_name.strip()
    if not name:
        return []
    candidates = [name]
    stripped = name
    if stripped.startswith("Test"):
        stripped = stripped[4:] or stripped
        candidates.append(stripped)
    if stripped.startswith("test_"):
        stripped = stripped[5:] or stripped
        candidates.append(stripped)
    if stripped.startswith("test") and len(stripped) > 4 and stripped[4].isupper():
        stripped = stripped[4:] or stripped
        candidates.append(stripped)
    for suffix in ("Test", "Tests", "Spec", "_test", "_spec"):
        if name.endswith(suffix) and len(name) > len(suffix):
            candidates.append(name[: -len(suffix)])
    # Keep order, drop empties/dupes
    out: list[str] = []
    for item in candidates:
        if item and item not in out:
            out.append(item)
    return out
