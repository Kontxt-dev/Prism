"""Bounded specialist tools. Identifier grep only — not a bug-pack engine."""

from __future__ import annotations

import json
import re
from typing import Any
from uuid import UUID

from app.intelligence.services import QueryService
from app.project_eval.paths import is_secret_path

_IDENT = re.compile(r"^[A-Za-z_][\w.]{0,120}$")

EVAL_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "search_codebase",
            "description": (
                "Hybrid search over the indexed codebase for a behavior or symbol "
                "already in the candidate pack. Returns ranked snippets."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search query from a candidate identifier or claim."},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_files",
            "description": "List indexed files or glob by exact basename/pattern. Paths only, not code.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "pattern": {"type": "string"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read an indexed file window. Prefer start_line/end_line or symbol.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "symbol": {"type": "string"},
                    "start_line": {"type": "integer"},
                    "end_line": {"type": "integer"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "grep_files",
            "description": (
                "Find every occurrence of an identifier you already have "
                "(function/class/variable name). Not a regex bug catalog."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "pattern": {"type": "string", "description": "Exact identifier, e.g. handleLogin"},
                    "path": {"type": "string"},
                },
                "required": ["pattern"],
            },
        },
    },
]


def is_identifier_pattern(pattern: str) -> bool:
    return bool(_IDENT.fullmatch((pattern or "").strip()))


async def dispatch_eval_tool(
    query: QueryService,
    *,
    project_id: UUID,
    overlay_project_id: UUID | None,
    name: str,
    arguments: dict[str, Any],
) -> str:
    if name == "search_codebase":
        q = str(arguments.get("query") or "").strip()[:300]
        if not q:
            return "empty query"
        hits = await query.search(
            project_id,
            q,
            overlay_project_id=overlay_project_id,
            limit=8,
            mode="hybrid",
        )
        rows = []
        for hit in hits[:8]:
            path = str(hit.get("path") or hit.get("file_path") or "")
            if is_secret_path(path):
                continue
            rows.append(
                {
                    "path": path,
                    "start_line": hit.get("start_line"),
                    "snippet": str(hit.get("chunk_text") or hit.get("text") or "")[:400],
                }
            )
        return json.dumps(rows)[:6000]
    if name == "list_files":
        listing = query.list_project_files(
            project_id,
            path=arguments.get("path") or None,
            pattern=arguments.get("pattern") or None,
            overlay_project_id=overlay_project_id,
        )
        return listing.render()[:4000]
    if name == "read_file":
        path = str(arguments.get("path") or "")
        if is_secret_path(path):
            return "secret path excluded"
        result = query.read_project_file(
            project_id,
            path=path,
            symbol=arguments.get("symbol") or None,
            start_line=arguments.get("start_line"),
            end_line=arguments.get("end_line"),
            overlay_project_id=overlay_project_id,
        )
        return result.render()[:8000]
    if name == "grep_files":
        pattern = str(arguments.get("pattern") or "").strip()
        if not is_identifier_pattern(pattern):
            return "eval grep_files is identifier-only; pass a symbol name, not a regex."
        grepped = query.grep_project_files(
            project_id,
            pattern=r"\b" + re.escape(pattern) + r"\b",
            path=arguments.get("path") or None,
            overlay_project_id=overlay_project_id,
        )
        return grepped.render()[:4000]
    return f"unknown tool {name}"
