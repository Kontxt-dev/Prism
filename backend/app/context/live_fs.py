"""Live read_file/list_files against a paired desktop Agent's disk.

This is an alternate data source for the same contract `ContextAssembler`
already serves from the index: both produce a `ListingResult`/`FileReadResult`
via the existing `file_listing.build_listing`/`file_reader.build_file_read`,
so everything downstream (rendering, citations) is unchanged regardless of
which source answered the call.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from app.config import settings
from app.intelligence.file_listing import ListingResult, build_listing
from app.intelligence.file_reader import FileReadResult, build_file_read
from app.intelligence.grep_search import GrepResult, build_grep
from app.services.agent_connection_registry import get_agent_registry
from app.services.agent_rpc_client import AgentRpcClient

_INVALID_PATH_CHARS = ("..",)


def _reject_unsafe(*values: str | None) -> None:
    for value in values:
        if not value:
            continue
        if any(bad in value for bad in _INVALID_PATH_CHARS):
            raise ValueError(f"Unsafe path segment: {value!r}")
        if value.startswith(("/", "\\")) or len(value) > 1 and value[1] == ":":
            raise ValueError(f"Absolute path not allowed: {value!r}")


async def _resolve_device_id(project: Any, user_id: UUID | None, session: Any) -> UUID | None:
    """project.device_id covers solo-owned projects; team projects link a
    device per member via project_device_links instead, so fall back to that
    table when the project itself carries no device_id."""
    device_id = getattr(project, "device_id", None)
    if device_id is not None or user_id is None or session is None:
        return device_id
    from app.repositories.project_device_link_repository import (
        ProjectDeviceLinkRepository,
    )

    return await ProjectDeviceLinkRepository(session).get_device_id(
        project_id=project.id, user_id=user_id
    )


async def is_live_available(project: Any, *, user_id: UUID | None = None, session: Any = None) -> bool:
    if not settings.agent_ws_enabled:
        return False
    device_id = await _resolve_device_id(project, user_id, session)
    if device_id is None:
        return False
    return get_agent_registry().is_connected(device_id)


async def live_list_files(
    project: Any,
    *,
    path: str | None,
    pattern: str | None,
    user_id: UUID | None = None,
    session: Any = None,
) -> ListingResult:
    _reject_unsafe(path, pattern)
    device_id = await _resolve_device_id(project, user_id, session)
    reply = await AgentRpcClient().request(
        device_id,
        "list_files",
        {"project_id": str(project.id), "path": path or "", "pattern": pattern or ""},
    )
    paths = reply.get("paths") or []
    return build_listing(paths, path=path, pattern=pattern)


async def live_read_file(
    project: Any,
    *,
    path: str,
    symbol: str | None,
    start_line: int | None,
    end_line: int | None,
    user_id: UUID | None = None,
    session: Any = None,
) -> FileReadResult:
    _reject_unsafe(path)
    device_id = await _resolve_device_id(project, user_id, session)
    reply = await AgentRpcClient().request(
        device_id,
        "read_file",
        {
            "project_id": str(project.id),
            "path": path,
            "start_line": start_line,
            "end_line": end_line,
        },
    )
    content = reply.get("content") or ""
    total_lines = int(reply.get("total_lines") or (content.count("\n") + 1 if content else 0))
    chunk = {
        "path": path,
        "start_line": 1,
        "end_line": total_lines,
        "text": content,
        "kind": "file_read",
    }
    from app.intelligence.dependencies import get_intelligence_repository

    symbol_rows = get_intelligence_repository().list_symbols_in_file(
        str(project.id), path, limit=200
    )
    return build_file_read(
        path=path,
        chunks=[chunk] if content else [],
        symbol_rows=symbol_rows,
        symbol=symbol,
        start_line=start_line,
        end_line=end_line,
    )


async def live_grep_files(
    project: Any,
    *,
    pattern: str,
    path: str | None,
    case_sensitive: bool,
    user_id: UUID | None = None,
    session: Any = None,
) -> GrepResult:
    _reject_unsafe(path)
    device_id = await _resolve_device_id(project, user_id, session)
    reply = await AgentRpcClient().request(
        device_id,
        "grep_files",
        {
            "project_id": str(project.id),
            "pattern": pattern,
            "path": path or "",
            "case_sensitive": case_sensitive,
        },
    )
    raw_matches = reply.get("matches") or []
    truncated = bool(reply.get("truncated"))
    return build_grep(raw_matches, pattern=pattern, path=path, truncated=truncated)
