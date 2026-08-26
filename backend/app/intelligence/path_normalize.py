"""Normalize repo-relative paths across Zoekt hits and the intelligence DB."""

from __future__ import annotations

from pathlib import PurePosixPath


def normalize_repo_relative_path(
    path: str | None,
    *,
    project_root_name: str | None = None,
    include_basename: bool = False,
) -> list[str]:
    """Return candidate path spellings to try against symbols.files.

    Handles Zoekt FileNames that include a leading repo folder (e.g. ``owncast/services/x.go``)
    when the DB stores ``services/x.go``.
    """
    raw = (path or "").replace("\\", "/").strip().lstrip("./")
    if not raw:
        return []
    candidates: list[str] = []
    seen: set[str] = set()

    def _add(value: str) -> None:
        v = value.replace("\\", "/").strip().lstrip("./")
        if not v or v in seen:
            return
        seen.add(v)
        candidates.append(v)

    _add(raw)

    parts = PurePosixPath(raw).parts
    if len(parts) >= 2:
        first = parts[0]
        rest = "/".join(parts[1:])
        root = (project_root_name or "").strip().strip("/")
        if root and first.lower() == root.lower():
            _add(rest)
        # UUID / prism-* clone dirs sometimes appear as a leading segment.
        if len(first) == 36 and first.count("-") == 4:
            _add(rest)
        if first.lower().startswith("prism-") and len(first) > 6:
            _add(rest)
        # Generic: if first segment has no extension and looks like a repo folder, try strip.
        if "." not in first and rest:
            _add(rest)

    if include_basename:
        base = PurePosixPath(raw).name
        if base and base != raw:
            _add(base)

    return candidates


def preferred_repo_relative_path(
    path: str | None,
    *,
    project_root_name: str | None = None,
) -> str:
    """Best single normalized path (first candidate)."""
    cands = normalize_repo_relative_path(path, project_root_name=project_root_name)
    return cands[0] if cands else (path or "").replace("\\", "/").lstrip("./")
