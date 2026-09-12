"""Exact/regex line search across a project's files — the grep-style tool.

Mirrors ``file_listing``: a pure rendering layer shared by the live (desktop
Agent) and index-based sources, so downstream rendering is identical
regardless of which one answered the call. Results here are leads only
(path + line + the matching line's text) — never citable on their own, since
they carry no verified surrounding context. Call read_file on a path to get
citable content.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

MAX_GREP_MATCHES = 200
_MAX_LINE_CHARS = 300


@dataclass
class GrepMatch:
    path: str
    line: int
    text: str


@dataclass
class GrepResult:
    """Rendered + structured result of one grep request."""

    kind: str
    pattern: str = ""
    path: str = ""
    matches: list[GrepMatch] = field(default_factory=list)
    total_matches: int = 0
    truncated: bool = False
    error: str = ""

    def render(self) -> str:
        """Format for the model's tool result (plain text, token-lean)."""
        scope = f" under '{self.path}'" if self.path else ""
        if self.kind == "invalid_pattern":
            detail = f": {self.error}" if self.error else ""
            return (
                f"'{self.pattern}' is not a valid regular expression{detail}. "
                "Fix the pattern and call grep_files again."
            )
        if self.kind == "empty":
            return f"No matches for '{self.pattern}'{scope}."

        lines = [f"{self.total_matches} match(es) for '{self.pattern}'{scope}:", ""]
        current_file = None
        for m in self.matches:
            if m.path != current_file:
                lines.append(f"{m.path}:")
                current_file = m.path
            lines.append(f"  {m.line:>6}| {_clip(m.text)}")
        if self.truncated:
            lines.append("")
            lines.append("  ... truncated - narrow `pattern` or `path` for the rest.")
        lines.append("")
        lines.append(
            "These are leads only, not citable — each line is shown with no verified "
            "context. Call read_file on a path above to see and cite the real code."
        )
        return "\n".join(lines)


def _clip(text: str, limit: int = _MAX_LINE_CHARS) -> str:
    stripped = text.strip("\n")
    return stripped if len(stripped) <= limit else stripped[: limit - 3] + "..."


def build_grep(
    raw_matches: list[dict[str, Any]],
    *,
    pattern: str,
    path: str | None = None,
    truncated: bool = False,
) -> GrepResult:
    matches = [
        GrepMatch(
            path=str(m["path"]).replace("\\", "/"),
            line=int(m["line"]),
            text=str(m.get("text") or ""),
        )
        for m in raw_matches
    ]
    matches.sort(key=lambda m: (m.path, m.line))
    return GrepResult(
        kind="matches" if matches else "empty",
        pattern=pattern,
        path=(path or "").replace("\\", "/").strip("/"),
        matches=matches,
        total_matches=len(matches),
        truncated=truncated,
    )


def grep_summary(result: GrepResult, *, sample: int = 5) -> dict[str, Any]:
    """Compact structured form for the UI's tool-output event."""
    return {
        "kind": result.kind,
        "pattern": result.pattern,
        "path": result.path,
        "match_count": result.total_matches,
        "truncated": result.truncated,
        "files": list(dict.fromkeys(m.path for m in result.matches))[:sample],
    }
