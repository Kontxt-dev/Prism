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
    get_chat_service,
    get_gpt_integration_service,
    get_project_repository,
    get_query_service,
)
from app.db.models.user import User
from app.repositories.project_repository import ProjectRepository
from app.schemas.gpt import GPTContextSymbol
from app.services.chat_service import ChatService
from app.services.gpt_integration_service import GPTIntegrationService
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
        McpToolDescriptor(
            name="plan_feature",
            description=(
                "Turn a vague feature request into a complete implementation contract: "
                "CHANGE SET (modify/create/wire/read), option questions if blocking "
                "decisions remain, then a Spec+Plan+Tasks prompt. Does not write code."
            ),
            input_schema={
                "type": "object",
                "required": ["project_id", "query"],
                "properties": {
                    "project_id": {"type": "string", "format": "uuid"},
                    "query": {"type": "string"},
                    "conversation_id": {"type": "string", "format": "uuid"},
                },
            },
        ),
        McpToolDescriptor(
            name="plan_feature_answer",
            description=(
                "Answer plan_feature select-only questions (option ids only) and "
                "resume the dual-loop planner."
            ),
            input_schema={
                "type": "object",
                "required": ["conversation_id", "round", "answers"],
                "properties": {
                    "conversation_id": {"type": "string", "format": "uuid"},
                    "round": {"type": "integer"},
                    "answers": {
                        "type": "object",
                        "additionalProperties": {
                            "type": "array",
                            "items": {"type": "string"},
                        },
                    },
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
    query_service: QueryService = Depends(get_query_service),
    chat_service: ChatService = Depends(get_chat_service),
) -> dict[str, Any]:
    name = body.name.strip().lower()
    args = body.arguments or {}

    if name == "list_projects":
        projects = await project_repository.list_for_user(current_user.id, limit=200)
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
            ctx = query_service.get_context(req.project_id, req.symbol_id, hops=2)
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

    if name == "plan_feature":
        conv_id = args.get("conversation_id")
        result = await chat_service.plan_feature_sync(
            current_user.id,
            project_id=UUID(str(args["project_id"])),
            query=str(args["query"]),
            conversation_id=UUID(str(conv_id)) if conv_id else None,
        )
        return {"ok": True, "result": result}

    if name == "plan_feature_answer":
        raw_answers = args.get("answers") or {}
        answers: dict[str, list[str]] = {}
        if isinstance(raw_answers, dict):
            for key, val in raw_answers.items():
                if isinstance(val, list):
                    answers[str(key)] = [str(x) for x in val]
                else:
                    answers[str(key)] = [str(val)]
        result = await chat_service.plan_feature_answer_sync(
            current_user.id,
            UUID(str(args["conversation_id"])),
            round=int(args.get("round") or 0),
            answers=answers,
        )
        return {"ok": True, "result": result}

    return {"ok": False, "error": f"unknown tool: {body.name}"}


@router.get("/health")
async def mcp_health() -> dict[str, str]:
    return {"status": "ok", "service": "prism-mcp"}
