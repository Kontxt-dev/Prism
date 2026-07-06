"""MCP Streamable HTTP transport endpoint.

Cursor connects to POST /mcp with X-Prism-Token header.
Protocol: JSON-RPC 2.0 over HTTP POST (MCP 2025-03-26 Streamable HTTP spec).
"""
from __future__ import annotations

import json
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from fastapi.responses import JSONResponse

from app.db.session import get_db_session
from app.mcp.auth import resolve_mcp_user
from app.mcp.protocol import (
    CallToolResult,
    InitializeResult,
    JsonRpcError,
    JsonRpcRequest,
    JsonRpcResponse,
    ListToolsResult,
    TextContent,
)
from app.mcp.tools import TOOL_DEFINITIONS, call_tool

mcp_router = APIRouter(tags=["mcp"])

_ERR_PARSE = -32700
_ERR_INVALID_REQUEST = -32600
_ERR_METHOD_NOT_FOUND = -32601
_ERR_INVALID_PARAMS = -32602
_ERR_INTERNAL = -32603


def _ok(req_id: Any, result: Any) -> JSONResponse:
    return JSONResponse(JsonRpcResponse(id=req_id, result=result).model_dump(exclude_none=True))


def _err(req_id: Any, code: int, msg: str) -> JSONResponse:
    return JSONResponse(
        JsonRpcResponse(id=req_id, error=JsonRpcError(code=code, message=msg)).model_dump(exclude_none=True),
    )


@mcp_router.post("/mcp")
async def mcp_endpoint(
    request: Request,
    user_id: UUID = Depends(resolve_mcp_user),
) -> JSONResponse:
    """Single HTTP endpoint for MCP Streamable HTTP transport."""
    try:
        body = await request.json()
    except Exception:
        return _err(None, _ERR_PARSE, "Parse error")

    # Support single request or batch
    if isinstance(body, list):
        responses = []
        async for session in get_db_session():
            for item in body:
                resp = await _handle_one(item, user_id, session)
                responses.append(resp)
        return JSONResponse(responses)

    rpc = JsonRpcRequest.model_validate(body)
    async for session in get_db_session():
        result = await _handle_one(body, user_id, session)
        return JSONResponse(result)

    return _err(None, _ERR_INTERNAL, "Internal error")


async def _handle_one(body: dict, user_id: UUID, session) -> dict:
    req_id = body.get("id")
    method = body.get("method", "")
    params = body.get("params") or {}

    if method == "initialize":
        result = InitializeResult()
        return JsonRpcResponse(id=req_id, result=result.model_dump()).model_dump(exclude_none=True)

    elif method == "tools/list":
        result = ListToolsResult(tools=TOOL_DEFINITIONS)
        return JsonRpcResponse(
            id=req_id,
            result=result.model_dump(),
        ).model_dump(exclude_none=True)

    elif method == "tools/call":
        tool_name = params.get("name", "")
        arguments = params.get("arguments") or {}

        text, is_error = await call_tool(tool_name, arguments, user_id, session)
        result = CallToolResult(
            content=[TextContent(text=text)],
            isError=is_error,
        )
        return JsonRpcResponse(id=req_id, result=result.model_dump()).model_dump(exclude_none=True)

    elif method == "notifications/initialized":
        # Notification — no response required but return empty success
        return JsonRpcResponse(id=req_id, result={}).model_dump(exclude_none=True)

    elif method == "ping":
        return JsonRpcResponse(id=req_id, result={}).model_dump(exclude_none=True)

    else:
        return JsonRpcResponse(
            id=req_id,
            error=JsonRpcError(code=_ERR_METHOD_NOT_FOUND, message=f"Method not found: {method}"),
        ).model_dump(exclude_none=True)
