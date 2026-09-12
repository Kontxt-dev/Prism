"""Backend-first pack for first-party chat / enhance (synthetic Gemini-valid tool rounds)."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from app.config import settings
from app.context.prompt_block import format_context_block
from app.intelligence.task_kind import (
    DEBUG,
    EXPLAIN,
    IMPLEMENT_NEW,
    content_span_count,
    looks_like_stack_setup,
    should_skip_drill,
    should_skip_prepack,
)

ASSEMBLE_FAIL_LOUD = (
    "Search failed or is temporarily unavailable. "
    "Do NOT invent file paths, APIs, or code behavior. "
    "Say that Prism could not retrieve codebase evidence "
    "and ask the user to retry after indexing/search recovers."
)

_CHAT_CONTEXT_BLOCK_MAX_CHARS = 9000


def _status(state: str, **extra: Any) -> dict[str, Any]:
    return {"type": "data-status", "data": {"state": state, **extra}, "transient": True}


def pinned_work_key_from_conversation(conversation: Any) -> str | None:
    raw = getattr(conversation, "pinned_work_keys", None) or {}
    pins = raw.get("pins") if isinstance(raw, dict) else None
    if not pins:
        return None
    for pin in pins:
        if not isinstance(pin, dict):
            continue
        value = (pin.get("value") or "").strip()
        kind = pin.get("type") or ""
        if kind == "jira_key" and value:
            return value
        if kind in {"notion_url", "notion_id"} and value:
            return value
    return None


def append_synthetic_tool_round(
    payload: list[dict[str, Any]],
    *,
    name: str,
    arguments: dict[str, Any],
    result: str,
    call_id: str | None = None,
) -> str:
    """Assistant function_call then tool function_response — ids must match."""
    call_id = call_id or f"prepack_{name}_{uuid.uuid4().hex[:10]}"
    payload.append(
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": call_id,
                    "type": "function",
                    "function": {
                        "name": name,
                        "arguments": json.dumps(arguments),
                    },
                }
            ],
        }
    )
    payload.append({"role": "tool", "tool_call_id": call_id, "content": result})
    return call_id


def sse_tool_events(
    *,
    call_id: str,
    name: str,
    arguments: dict[str, Any],
    output: dict[str, Any] | None = None,
    error: str | None = None,
) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = [
        {"type": "start-step"},
        {
            "type": "tool-input-start",
            "toolCallId": call_id,
            "toolName": name,
            "dynamic": True,
        },
        {
            "type": "tool-input-available",
            "toolCallId": call_id,
            "toolName": name,
            "input": arguments,
            "dynamic": True,
        },
    ]
    if error:
        events.append(
            {
                "type": "tool-output-error",
                "toolCallId": call_id,
                "errorText": error,
                "dynamic": True,
            }
        )
    else:
        events.append(
            {
                "type": "tool-output-available",
                "toolCallId": call_id,
                "toolName": name,
                "output": output or {},
                "dynamic": True,
            }
        )
    events.append({"type": "finish-step"})
    return events


def compact_ledger_message(prior: list[Any]) -> dict[str, Any] | None:
    for message in reversed(prior or []):
        if getattr(message, "role", None) != "assistant":
            continue
        ctx = getattr(message, "retrieved_context", None) or {}
        if not isinstance(ctx, dict) or not ctx:
            continue
        paths = list(ctx.get("auto_read_paths") or [])
        if not paths:
            paths = [
                str(s.get("file_path") or "")
                for s in (ctx.get("symbols") or [])[:8]
                if s.get("file_path")
            ]
        paths = [p for p in paths if p][:8]
        kind = ctx.get("task_kind") or ""
        mode = ctx.get("mode") or ""
        opened = ", ".join(paths) if paths else "(none recorded)"
        return {
            "role": "user",
            "content": (
                "[Prior evidence ledger — not a substitute for a new search. "
                f"task_kind={kind or '?'} mode={mode or '?'}. "
                f"Previously opened: {opened}]"
            ),
        }
    return None


def attach_ledger(context_data: dict[str, Any], *, task_kind: str) -> dict[str, Any]:
    data = dict(context_data or {})
    data["task_kind"] = task_kind
    symbols = data.get("symbols") or []
    spans = []
    for row in symbols:
        channels = row.get("match_channels") or []
        if "read_file" not in channels and row.get("kind") != "file_read":
            continue
        code = (row.get("code") or row.get("chunk_text") or "")[:8000]
        if not str(code).strip():
            continue
        spans.append(
            {
                "file_path": row.get("file_path"),
                "lines": row.get("lines"),
                "qualified_name": row.get("qualified_name"),
                "channels": channels,
            }
        )
    data["evidence_ledger"] = {
        "version": 1,
        "spans": spans[:24],
        "task_kind": task_kind,
        "mode": data.get("mode"),
    }
    return data


def make_read_cache_key(
    path: str,
    symbol: str | None = None,
    start: Any = None,
    end: Any = None,
) -> str:
    """Must match live read_file cache keys in chat_service."""
    return "|".join(
        [
            (path or "").lower(),
            (symbol or "").lower(),
            str(start or ""),
            str(end or ""),
        ]
    )


def make_listing_cache_key(path: str | None = None, pattern: str | None = None) -> str:
    return f"{(path or '').lower()}|{(pattern or '').lower()}"


def make_grep_cache_key(
    pattern: str, path: str | None = None, case_sensitive: bool = True
) -> str:
    """Must match live grep_files cache keys in chat_service."""
    return f"{pattern}|{(path or '').lower()}|{bool(case_sensitive)}"


def _truncate_search_block(block: str) -> str:
    if len(block) <= _CHAT_CONTEXT_BLOCK_MAX_CHARS:
        return block
    return block[:_CHAT_CONTEXT_BLOCK_MAX_CHARS] + "\n... (truncated)\n[/Prism context]"


def _read_tool_result(symbol: dict[str, Any]) -> str:
    path = symbol.get("file_path") or ""
    lines = symbol.get("lines") or "?"
    code = symbol.get("code") or symbol.get("chunk_text") or ""
    return (
        f"{path}  showing {lines}\n\n{code}\n\n"
        f"Exact file content with real line numbers. Cite it as `{path}:{lines}` "
        "and quote the lines verbatim."
    )


@dataclass
class GroundingResult:
    task_kind: str
    context_data: dict[str, Any] = field(default_factory=dict)
    events: list[dict[str, Any]] = field(default_factory=list)
    did_prepack: bool = False
    assemble_failed: bool = False
    content_spans: int = 0
    skip_drill: bool = False
    seen_search_queries: dict[str, dict[str, Any]] = field(default_factory=dict)
    seen_reads: dict[str, dict[str, Any]] = field(default_factory=dict)
    seen_listings: dict[str, dict[str, Any]] = field(default_factory=dict)
    mandatory_open_questions: list[str] = field(default_factory=list)


async def run_prepack(
    *,
    assembler: Any,
    user_id: UUID,
    project_id: UUID,
    query: str,
    task_kind: str,
    payload: list[dict[str, Any]],
    db_session: Any = None,
    overlay_project_id: UUID | None = None,
    prefer_scaffold: bool = False,
    pinned_work_key: str | None = None,
    include_work: bool = True,
    project_name: str = "",
    enhance_open_questions: bool = False,
    search_limit: int = 12,
) -> GroundingResult:
    result = GroundingResult(task_kind=task_kind)
    if should_skip_prepack(task_kind) or not getattr(settings, "chat_prepack_enabled", True):
        return result

    result.did_prepack = True
    result.events.append(_status("searching"))
    about_setup = looks_like_stack_setup(query)
    try:
        assembled = await assembler.assemble(
            user_id=user_id,
            project_id=project_id,
            query=query,
            db_session=db_session,
            limit=search_limit,
            self_correct=True,
            about_project_setup=about_setup,
            overlay_project_id=overlay_project_id,
            prefer_scaffold=prefer_scaffold or task_kind == IMPLEMENT_NEW,
            pinned_work_key=pinned_work_key,
            auto_read=True,
            include_memory=False,
            include_work=include_work,
        )
        round_context = assembled.to_retrieved_context()
        round_context["project_name"] = project_name
        context_block = format_context_block(round_context)
        tool_result = _truncate_search_block(context_block) or (
            "No relevant evidence found in the codebase."
        )
        if enhance_open_questions:
            tool_result += (
                "\n\n[Reminder: the canvas has an '## Open Questions' "
                "section. If the evidence above answers or narrows any "
                "item listed there, you MUST call propose_canvas_edit "
                "now — in this same round, before replying in chat — to "
                "fold the answer into the canvas (replace or remove that "
                "bullet). Do not leave a resolved question marked open.]"
            )
        symbols = round_context.get("symbols") or []
        files = list(
            dict.fromkeys(s.get("file_path") for s in symbols if s.get("file_path"))
        )[:5]
        search_output = {
            "query": query,
            "confidence": round_context.get("confidence"),
            "result_count": len(symbols),
            "files": files,
        }
        call_id = append_synthetic_tool_round(
            payload,
            name="search_codebase",
            arguments={"query": query},
            result=tool_result,
        )
        result.events.extend(
            sse_tool_events(
                call_id=call_id,
                name="search_codebase",
                arguments={"query": query},
                output=search_output,
            )
        )
        result.seen_search_queries[query.strip().lower()] = {
            "result": tool_result,
            "output": search_output,
            "round": 1,
        }
        result.context_data = attach_ledger(round_context, task_kind=task_kind)

        if task_kind == IMPLEMENT_NEW:
            from app.intelligence.query_literals import extract_query_literals
            from app.intelligence.subject_grounding import hit_text_blob

            route_literals = list(extract_query_literals(query).routes)
            if route_literals:
                evidence_blob = "\n".join(hit_text_blob(s) for s in symbols).lower()
                for route in route_literals:
                    if route.lower() not in evidence_blob:
                        result.mandatory_open_questions.append(
                            f"API route `{route}` was not found in the indexed codebase"
                            " — confirm it exists before implementing or list as Open Question"
                        )
        gap = round_context.get("composition_open_question")
        if gap and gap not in result.mandatory_open_questions:
            result.mandatory_open_questions.append(str(gap))
        if result.mandatory_open_questions:
            result.context_data["mandatory_open_questions"] = result.mandatory_open_questions

        listing_rows = [
            s
            for s in symbols
            if "scaffold_listing" in (s.get("match_channels") or [])
        ]
        for listing in listing_rows[:2]:
            path = listing.get("file_path") or ""
            rendered = listing.get("code") or listing.get("chunk_text") or ""
            list_id = append_synthetic_tool_round(
                payload,
                name="list_files",
                arguments={"path": path},
                result=str(rendered),
            )
            result.events.append(_status("searching"))
            result.events.extend(
                sse_tool_events(
                    call_id=list_id,
                    name="list_files",
                    arguments={"path": path},
                    output={"kind": "tree", "path": path},
                )
            )
            result.seen_listings[make_listing_cache_key(path)] = {
                "result": str(rendered),
                "output": {"kind": "tree", "path": path},
                "round": 1,
            }

        result.events.append(_status("reading file"))
        for row in symbols:
            channels = row.get("match_channels") or []
            if "read_file" not in channels and row.get("kind") != "file_read":
                continue
            path = row.get("file_path") or ""
            rendered = _read_tool_result(row)
            args = {"path": path}
            read_id = append_synthetic_tool_round(
                payload,
                name="read_file",
                arguments=args,
                result=rendered,
            )
            result.events.extend(
                sse_tool_events(
                    call_id=read_id,
                    name="read_file",
                    arguments=args,
                    output={
                        "kind": "content",
                        "path": path,
                        "lines_returned": str(row.get("lines") or ""),
                    },
                )
            )
            read_key = make_read_cache_key(path)
            cached_entry = {
                "result": rendered,
                "output": {
                    "kind": "content",
                    "path": path,
                    "lines_returned": str(row.get("lines") or ""),
                },
                "round": 1,
            }
            result.seen_reads[read_key] = cached_entry
            lines = str(row.get("lines") or "")
            start_s, _, end_s = lines.partition("-")
            try:
                start_n = int(start_s) if start_s else None
                end_n = int(end_s or start_s) if (end_s or start_s) else None
            except ValueError:
                start_n, end_n = None, None
            symbol = str(row.get("qualified_name") or "").rsplit(".", 1)[-1] or None
            if "/" in str(symbol) or (symbol or "").endswith((".py", ".ts", ".tsx", ".js")):
                symbol = None
            lined = make_read_cache_key(path, symbol, start_n, end_n)
            if lined != read_key:
                result.seen_reads[lined] = cached_entry

        result.content_spans = content_span_count(symbols)
        ans = round_context.get("answerability") or {}
        missing_obl = bool(ans.get("uncovered_obligations") or ans.get("missing_entities"))
        result.skip_drill = should_skip_drill(
            task_kind,
            content_spans=result.content_spans,
            query=query,
            symbols=symbols,
            missing_obligations=missing_obl,
            hop_pending=bool(round_context.get("hop_pending")),
        )
        if task_kind == DEBUG:
            result.skip_drill = False
        if task_kind == IMPLEMENT_NEW:
            result.skip_drill = False
        result.events.append(
            _status("grounding", sources=len(symbols) or result.content_spans)
        )
        return result
    except Exception:
        result.assemble_failed = True
        call_id = append_synthetic_tool_round(
            payload,
            name="search_codebase",
            arguments={"query": query},
            result=ASSEMBLE_FAIL_LOUD,
        )
        result.events.extend(
            sse_tool_events(
                call_id=call_id,
                name="search_codebase",
                arguments={"query": query},
                error="Search failed",
            )
        )
        result.context_data = attach_ledger(
            {"task_kind": task_kind, "symbols": [], "warnings": [ASSEMBLE_FAIL_LOUD]},
            task_kind=task_kind,
        )
        result.skip_drill = True
        return result
