"""Agentless-style hierarchical localization: file → symbol → span."""

from __future__ import annotations

from typing import Any


def localize_targets(
    pack: dict[str, Any] | None,
    *,
    max_files: int = 5,
    max_spans: int = 8,
) -> list[dict[str, Any]]:
    """
    Derive localized edit/read targets from packed evidence.
    Each target: {file_path, qualified_name?, start_line?, end_line?, role}
    """
    if not pack:
        return []
    targets: list[dict[str, Any]] = []
    seen: set[str] = set()

    def _add(item: dict[str, Any], role: str) -> None:
        fp = item.get("file_path") or item.get("path")
        if not fp:
            return
        start = item.get("start_line") or item.get("chunk_start_line")
        end = item.get("end_line") or item.get("chunk_end_line")
        qn = item.get("qualified_name") or item.get("name")
        key = f"{fp}:{qn}:{start}:{end}"
        if key in seen:
            return
        seen.add(key)
        targets.append(
            {
                "file_path": str(fp),
                "qualified_name": qn,
                "start_line": start,
                "end_line": end,
                "role": role,
            }
        )

    for item in (pack.get("primary_evidence") or [])[:max_files]:
        if isinstance(item, dict):
            _add(item, "primary")
    for item in (pack.get("definitions") or [])[: max(2, max_files // 2)]:
        if isinstance(item, dict):
            _add(item, "definition")
    if len(targets) < max_spans:
        for item in (pack.get("related_evidence") or [])[:3]:
            if isinstance(item, dict):
                _add(item, "related")
            if len(targets) >= max_spans:
                break
    return targets[:max_spans]


def localize_paths(targets: list[dict[str, Any]], *, limit: int = 5) -> list[str]:
    paths: list[str] = []
    seen: set[str] = set()
    for t in targets:
        fp = t.get("file_path")
        if fp and fp not in seen:
            seen.add(fp)
            paths.append(str(fp))
        if len(paths) >= limit:
            break
    return paths


def format_localize_block(targets: list[dict[str, Any]]) -> str:
    if not targets:
        return "(none — explore only if pack is thin)"
    lines: list[str] = []
    for t in targets:
        fp = t.get("file_path") or "?"
        qn = t.get("qualified_name") or ""
        start = t.get("start_line")
        end = t.get("end_line")
        span = ""
        if start is not None:
            span = f":{start}" + (f"-{end}" if end is not None else "")
        bit = f"- {fp}{span}"
        if qn:
            bit += f" ({qn})"
        role = t.get("role")
        if role:
            bit += f" [{role}]"
        lines.append(bit)
    return "\n".join(lines)
