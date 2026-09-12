"""Prism MCP-compatible tool surface (search / fetch / remember / list_projects).

Exposed as HTTP JSON tools under /api/v1/mcp so ChatGPT Apps, Cursor, and
Claude Desktop can call the same ContextAssembler as the browser extensions.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.api.dependencies import enforce_gpt_rate_limit, get_current_user
from app.api.intelligence_dependencies import (
    get_gpt_integration_service,
    get_project_repository,
    get_project_service,
    get_query_service,
)
from app.db.models.user import User
from app.repositories.project_repository import ProjectRepository
from app.schemas.gpt import GPTContextSymbol
from app.services.gpt_integration_service import GPTIntegrationService
from app.services.project_service import ProjectService
from app.intelligence.services import QueryService

router = APIRouter(prefix="/mcp", tags=["mcp"])


class McpToolDescriptor(BaseModel):
    name: str
    description: str
    input_schema: dict[str, Any]


class McpToolCallRequest(BaseModel):
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class McpRememberRequest(BaseModel):
    project_id: UUID
    text: str = Field(..., min_length=1, max_length=2000)
    file_path: str | None = None


class McpSearchRequest(BaseModel):
    project_id: UUID
    query: str = Field(..., min_length=1, max_length=1000)
    limit: int = Field(default=12, ge=1, le=20)


class McpFetchRequest(BaseModel):
    project_id: UUID
    symbol_id: str | None = None
    file_path: str | None = None
    query: str | None = Field(default=None, max_length=1000)


@router.get("/tools")
async def list_tools(
    _rate_limit: None = Depends(enforce_gpt_rate_limit),
    _user: User = Depends(get_current_user),
) -> list[McpToolDescriptor]:
    return [
        McpToolDescriptor(
            name="list_projects",
            description="List Prism projects available to the current user.",
            input_schema={"type": "object", "properties": {}},
        ),
        McpToolDescriptor(
            name="search",
            description=(
                "Search the Prism Context Brain for code evidence, prior chat "
                "memory, and related work for a project query."
            ),
            input_schema={
                "type": "object",
                "required": ["project_id", "query"],
                "properties": {
                    "project_id": {"type": "string", "format": "uuid"},
                    "query": {"type": "string"},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 20},
                },
            },
        ),
        McpToolDescriptor(
            name="fetch",
            description="Fetch detailed evidence for a symbol or by re-running a focused query.",
            input_schema={
                "type": "object",
                "required": ["project_id"],
                "properties": {
                    "project_id": {"type": "string", "format": "uuid"},
                    "symbol_id": {"type": "string"},
                    "file_path": {"type": "string"},
                    "query": {"type": "string"},
                },
            },
        ),
        McpToolDescriptor(
            name="remember",
            description="Write a durable fact into Prism memory for a project.",
            input_schema={
                "type": "object",
                "required": ["project_id", "text"],
                "properties": {
                    "project_id": {"type": "string", "format": "uuid"},
                    "text": {"type": "string"},
                    "file_path": {"type": "string"},
                },
            },
        ),
    ]


@router.post("/tools/call")
async def call_tool(
    body: McpToolCallRequest,
    _rate_limit: None = Depends(enforce_gpt_rate_limit),
    current_user: User = Depends(get_current_user),
    gpt_service: GPTIntegrationService = Depends(get_gpt_integration_service),
    project_repository: ProjectRepository = Depends(get_project_repository),
    project_service: ProjectService = Depends(get_project_service),
    query_service: QueryService = Depends(get_query_service),
) -> dict[str, Any]:
    name = body.name.strip().lower()
    args = body.arguments or {}

    if name == "list_projects":
        projects = await project_repository.list_for_user_or_member(current_user.id, limit=200)
        return {
            "ok": True,
            "result": [
                {"id": str(p.id), "name": p.name, "index_status": p.index_status}
                for p in projects
            ],
        }

    if name == "search":
        req = McpSearchRequest(
            project_id=UUID(str(args["project_id"])),
            query=str(args["query"]),
            limit=int(args.get("limit") or 12),
        )
        result = await gpt_service.get_context(
            current_user.id,
            project_id=req.project_id,
            project_name=None,
            query=req.query,
            limit=req.limit,
            provider="mcp",
        )
        return {
            "ok": True,
            "result": {
                "session_id": str(result["session"].id),
                "project_id": str(result["project"].id),
                "project_name": result["project"].name,
                "confidence": result.get("confidence"),
                "answerability": result.get("answerability"),
                "query_class": result.get("query_class"),
                "warnings": result.get("warnings") or [],
                "instructions": result.get("instructions"),
                "symbols": [GPTContextSymbol(**s).model_dump() for s in result["symbols"]],
                "memories": result.get("memories") or [],
                "work_items": result.get("work_items") or [],
                "pack": result.get("pack"),
            },
        }

    if name == "fetch":
        req = McpFetchRequest(
            project_id=UUID(str(args["project_id"])),
            symbol_id=args.get("symbol_id"),
            file_path=args.get("file_path"),
            query=args.get("query"),
        )
        if req.symbol_id:
            await project_service.get_for_user(current_user.id, req.project_id)
            overlay_id = await project_service.active_overlay_id(
                current_user.id, req.project_id
            )
            ctx = query_service.get_context(
                req.project_id,
                req.symbol_id,
                hops=2,
                overlay_project_id=overlay_id,
            )
            return {"ok": True, "result": ctx}
        q = req.query or req.file_path or ""
        if not q:
            return {"ok": False, "error": "symbol_id, file_path, or query required"}
        result = await gpt_service.get_context(
            current_user.id,
            project_id=req.project_id,
            project_name=None,
            query=q,
            limit=8,
            provider="mcp",
        )
        return {
            "ok": True,
            "result": {
                "symbols": [GPTContextSymbol(**s).model_dump() for s in result["symbols"]],
                "pack": result.get("pack"),
                "confidence": result.get("confidence"),
                "answerability": result.get("answerability"),
            },
        }

    if name == "remember":
        req = McpRememberRequest(
            project_id=UUID(str(args["project_id"])),
            text=str(args["text"]),
            file_path=args.get("file_path"),
        )
        stored = await gpt_service.remember(
            current_user.id,
            project_id=req.project_id,
            text=req.text,
            provider="mcp",
            file_path=req.file_path,
        )
        return {"ok": True, "result": stored}

    return {"ok": False, "error": f"unknown tool: {body.name}"}


@router.get("/health")
async def mcp_health() -> dict[str, str]:
    return {"status": "ok", "service": "prism-mcp"}
