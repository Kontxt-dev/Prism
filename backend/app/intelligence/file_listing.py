"""Directory listing and glob lookup over a project's indexed file inventory."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

MAX_ENTRIES = 200
_MAX_FILES_PER_DIR = 200


@dataclass
class DirEntry:
    name: str
    file_count: int


@dataclass
class ListingResult:
    """Rendered + structured result of one listing request."""

    kind: str
    path: str = ""
    pattern: str = ""
    directories: list[DirEntry] = field(default_factory=list)
    files: list[str] = field(default_factory=list)
    total_files: int = 0
    truncated: bool = False
    resolved_from: str = ""
    candidates: list[str] = field(default_factory=list)

    def render(self) -> str:
        """Format for the model's tool result (plain text, token-lean)."""
        if self.kind == "not_found":
            head = (
                f"No indexed directory matches '{self.path}'."
                if self.path
                else "No indexed files match that request."
            )
            if self.candidates:
                return (
                    head
                    + "\n\nDirectories that look close:\n"
                    + "\n".join(f"  {c}/" for c in self.candidates)
                    + "\n\nRe-call list_files with one of these paths."
                )
            return head + " The project may not be indexed yet."

        lines: list[str] = []
        if self.kind == "glob":
            lines.append(f"{self.total_files} file(s) matching '{self.pattern}':")
        else:
            label = f"{self.path}/" if self.path else "<repo root>"
            if self.resolved_from:
                label += f"  (resolved from '{self.resolved_from}')"
            lines.append(f"{label} - {self.total_files} file(s) below this directory:")

        for entry in self.directories:
            lines.append(f"  {entry.name}/  ({entry.file_count} files)")
        for path in self.files:
            lines.append(f"  {path}")

        if not self.directories and not self.files:
            lines.append("  (empty)")
        if self.truncated:
            lines.append("  ... truncated - narrow with `path` or `pattern`.")
        lines.append(
            "\nThese paths come from the file index, not from retrieved code. "
            "Call search_codebase on a path you want to quote before citing it."
        )
        return "\n".join(lines)


def _normalize(path: str) -> str:
    return (path or "").replace("\\", "/").strip().strip("/")


def glob_to_regex(pattern: str) -> re.Pattern[str]:
    """Translate a git-style glob to a regex; ``*`` stops at ``/``, ``**`` does not."""
    out: list[str] = ["(?s:"]
    i = 0
    n = len(pattern)
    while i < n:
        char = pattern[i]
        if char == "*":
            if pattern[i : i + 3] == "**/":
                out.append("(?:.*/)?")
                i += 3
                continue
            if pattern[i : i + 2] == "**":
                out.append(".*")
                i += 2
                continue
            out.append("[^/]*")
            i += 1
            continue
        if char == "?":
            out.append("[^/]")
            i += 1
            continue
        if char == "[":
            j = i + 1
            if j < n and pattern[j] in "!^":
                j += 1
            if j < n and pattern[j] == "]":
                j += 1
            while j < n and pattern[j] != "]":
                j += 1
            if j >= n:
                out.append(re.escape(char))
                i += 1
                continue
            inner = pattern[i + 1 : j]
            if inner[:1] in ("!", "^"):
                inner = "^" + inner[1:]
            out.append(f"[{inner}]")
            i = j + 1
            continue
        out.append(re.escape(char))
        i += 1
    out.append(r")\Z")
    return re.compile("".join(out), re.IGNORECASE)


def _match_glob(paths: list[str], pattern: str) -> list[str]:
    if "/" not in pattern:
        pattern = f"**/{pattern}"
    regex = glob_to_regex(pattern)
    return sorted(p for p in paths if regex.match(p))


def _directories(paths: list[str]) -> set[str]:
    dirs: set[str] = set()
    for path in paths:
        parts = path.split("/")[:-1]
        for depth in range(1, len(parts) + 1):
            dirs.add("/".join(parts[:depth]))
    return dirs


def _resolve_directory(paths: list[str], wanted: str) -> tuple[str, str] | None:
    """Return (resolved_dir, resolved_from) for an exact or trailing-segment match."""
    dirs = _directories(paths)
    if wanted in dirs:
        return wanted, ""
    suffix_hits = sorted(d for d in dirs if d.endswith("/" + wanted))
    if len(suffix_hits) == 1:
        return suffix_hits[0], wanted
    return None


def _candidates(paths: list[str], wanted: str, *, limit: int = 10) -> list[str]:
    lowered = wanted.lower()
    scored: list[tuple[int, int, str]] = []
    for directory in _directories(paths):
        leaf = directory.rsplit("/", 1)[-1].lower()
        if leaf == lowered:
            rank = 0
        elif lowered in leaf:
            rank = 1
        elif lowered in directory.lower():
            rank = 2
        else:
            continue
        scored.append((rank, len(directory), directory))
    scored.sort()
    return [directory for _, _, directory in scored[:limit]]


def build_listing(
    file_paths: list[str],
    *,
    path: str | None = None,
    pattern: str | None = None,
    max_entries: int = MAX_ENTRIES,
) -> ListingResult:
    """List one directory level, or glob the whole tree when ``pattern`` is given."""
    paths = sorted({_normalize(p) for p in file_paths if _normalize(p)})
    wanted = _normalize(path or "")
    pattern = (pattern or "").replace("\\", "/").strip()

    if pattern:
        scope = paths
        if wanted:
            resolved = _resolve_directory(paths, wanted)
            if resolved is None:
                return ListingResult(
                    kind="not_found",
                    path=wanted,
                    pattern=pattern,
                    candidates=_candidates(paths, wanted),
                )
            scope = [p for p in paths if p.startswith(resolved[0] + "/")]
        matches = _match_glob(scope, pattern)
        return ListingResult(
            kind="glob",
            path=wanted,
            pattern=pattern,
            files=matches[:max_entries],
            total_files=len(matches),
            truncated=len(matches) > max_entries,
        )

    resolved_from = ""
    if wanted:
        resolved = _resolve_directory(paths, wanted)
        if resolved is None:
            return ListingResult(
                kind="not_found", path=wanted, candidates=_candidates(paths, wanted)
            )
        wanted, resolved_from = resolved

    prefix = f"{wanted}/" if wanted else ""
    below = [p for p in paths if p.startswith(prefix)]
    depth = len(prefix)

    child_files: list[str] = []
    child_dir_counts: dict[str, int] = {}
    for full in below:
        rest = full[depth:]
        head, sep, _ = rest.partition("/")
        if sep:
            child_dir_counts[head] = child_dir_counts.get(head, 0) + 1
        else:
            child_files.append(rest)

    directories = [
        DirEntry(name=name, file_count=count)
        for name, count in sorted(child_dir_counts.items())
    ]
    child_files.sort()

    shown_dirs = directories[:max_entries]
    budget = min(max(max_entries - len(shown_dirs), 0), _MAX_FILES_PER_DIR)
    shown_files = child_files[:budget]
    return ListingResult(
        kind="tree",
        path=wanted,
        directories=shown_dirs,
        files=shown_files,
        total_files=len(below),
        truncated=len(shown_dirs) < len(directories) or len(shown_files) < len(child_files),
        resolved_from=resolved_from,
    )


def listing_summary(result: ListingResult, *, sample: int = 5) -> dict[str, Any]:
    """Compact structured form for the UI's tool-output event."""
    prefix = f"{result.path}/" if result.kind == "tree" and result.path else ""
    return {
        "kind": result.kind,
        "path": result.path,
        "pattern": result.pattern,
        "directory_count": len(result.directories),
        "file_count": result.total_files,
        "truncated": result.truncated,
        "files": [f"{prefix}{name}" for name in result.files[:sample]],
    }
