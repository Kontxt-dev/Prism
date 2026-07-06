"""MCP JSON-RPC message types (MCP 2025-03 spec subset)."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


# ── JSON-RPC base ────────────────────────────────────────────────────────────

class JsonRpcRequest(BaseModel):
    jsonrpc: Literal["2.0"] = "2.0"
    id: int | str | None = None
    method: str
    params: dict[str, Any] | None = None


class JsonRpcError(BaseModel):
    code: int
    message: str
    data: Any | None = None


class JsonRpcResponse(BaseModel):
    jsonrpc: Literal["2.0"] = "2.0"
    id: int | str | None = None
    result: Any | None = None
    error: JsonRpcError | None = None


# ── MCP tool schema ──────────────────────────────────────────────────────────

class ToolInputProperty(BaseModel):
    type: str
    description: str | None = None


class ToolInputSchema(BaseModel):
    type: Literal["object"] = "object"
    properties: dict[str, ToolInputProperty] = Field(default_factory=dict)
    required: list[str] = Field(default_factory=list)


class ToolDefinition(BaseModel):
    name: str
    description: str
    inputSchema: ToolInputSchema


# ── MCP content ─────────────────────────────────────────────────────────────

class TextContent(BaseModel):
    type: Literal["text"] = "text"
    text: str


# ── Capability declarations ──────────────────────────────────────────────────

class ServerCapabilities(BaseModel):
    tools: dict = Field(default_factory=lambda: {"listChanged": False})


class ServerInfo(BaseModel):
    name: str = "prism"
    version: str = "0.1.0"


class InitializeResult(BaseModel):
    protocolVersion: str = "2025-03-26"
    capabilities: ServerCapabilities = Field(default_factory=ServerCapabilities)
    serverInfo: ServerInfo = Field(default_factory=ServerInfo)


class ListToolsResult(BaseModel):
    tools: list[ToolDefinition]


class CallToolResult(BaseModel):
    content: list[TextContent]
    isError: bool = False
