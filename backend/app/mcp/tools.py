"""MCP tool implementations.

Each tool receives the resolved user_id and any call arguments from Cursor.
"""
from __future__ import annotations

import json
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.mcp.protocol import ToolDefinition, ToolInputProperty, ToolInputSchema
from app.repositories.connection_repository import ConnectionRepository
from app.repositories.project_repository import ProjectRepository
from app.repositories.task_repository import TaskRepository

# ── Tool registry ────────────────────────────────────────────────────────────

TOOL_DEFINITIONS: list[ToolDefinition] = [
    ToolDefinition(
        name="prism_health",
        description="Check that the Prism MCP connection is working. Returns server version and user context.",
        inputSchema=ToolInputSchema(),
    ),
    ToolDefinition(
        name="prism_list_projects",
        description="List your connected Prism projects with index status.",
        inputSchema=ToolInputSchema(),
    ),
    ToolDefinition(
        name="prism_list_tasks",
        description="List your recent Prism tasks.",
        inputSchema=ToolInputSchema(
            properties={
                "limit": ToolInputProperty(type="integer", description="Max tasks to return (default 5)")
            },
        ),
    ),
    ToolDefinition(
        name="prism_get_task",
        description="Get a specific Prism task by ID including its parsed intent and status.",
        inputSchema=ToolInputSchema(
            properties={
                "task_id": ToolInputProperty(type="string", description="UUID of the task")
            },
            required=["task_id"],
        ),
    ),
    ToolDefinition(
        name="prism_create_task",
        description="Create a new Prism task from a natural language description.",
        inputSchema=ToolInputSchema(
            properties={
                "description": ToolInputProperty(type="string", description="What you want to build or fix"),
                "project_id": ToolInputProperty(type="string", description="Optional project UUID to scope the task"),
            },
            required=["description"],
        ),
    ),
    ToolDefinition(
        name="prism_get_connection_status",
        description="Get the current Prism Bridge and project connection status.",
        inputSchema=ToolInputSchema(),
    ),
    ToolDefinition(
        name="prism_sync_workspace",
        description=(
            "Register the current Cursor project folder with Prism so it appears on the dashboard "
            "and indexing can start. Pass the absolute workspace root path."
        ),
        inputSchema=ToolInputSchema(
            properties={
                "path": ToolInputProperty(
                    type="string",
                    description="Absolute path to the project root folder open in Cursor",
                ),
            },
            required=["path"],
        ),
    ),
]

TOOL_MAP = {t.name: t for t in TOOL_DEFINITIONS}


# ── Tool dispatcher ──────────────────────────────────────────────────────────

async def call_tool(
    name: str,
    arguments: dict[str, Any],
    user_id: UUID,
    session: AsyncSession,
) -> tuple[str, bool]:
    """Returns (text_result, is_error)."""
    try:
        if name == "prism_health":
            return await _health(user_id, session), False
        elif name == "prism_list_projects":
            return await _list_projects(user_id, session), False
        elif name == "prism_list_tasks":
            limit = int(arguments.get("limit", 5))
            return await _list_tasks(user_id, limit, session), False
        elif name == "prism_get_task":
            task_id = arguments.get("task_id", "")
            return await _get_task(user_id, UUID(task_id), session), False
        elif name == "prism_create_task":
            description = arguments.get("description", "")
            project_id_str = arguments.get("project_id")
            return await _create_task(user_id, description, project_id_str, session), False
        elif name == "prism_get_connection_status":
            return await _connection_status(user_id, session), False
        elif name == "prism_sync_workspace":
            path = arguments.get("path", "")
            return await _sync_workspace(user_id, path, session), False
        else:
            return f"Unknown tool: {name}", True
    except Exception as exc:  # noqa: BLE001
        return f"Tool error: {exc}", True


# ── Tool implementations ─────────────────────────────────────────────────────

async def _health(user_id: UUID, session: AsyncSession) -> str:
    return json.dumps({
        "status": "ok",
        "server": "prism",
        "version": "0.1.0",
        "user_id": str(user_id),
    })


async def _list_projects(user_id: UUID, session: AsyncSession) -> str:
    repo = ProjectRepository(session)
    projects = await repo.list_for_user(user_id, limit=20)
    items = [
        {
            "id": str(p.id),
            "name": p.name,
            "root_path": p.root_path,
            "index_status": p.index_status,
            "file_count": p.file_count,
            "last_synced_at": p.last_synced_at.isoformat() if p.last_synced_at else None,
        }
        for p in projects
    ]
    return json.dumps({"projects": items, "count": len(items)})


async def _list_tasks(user_id: UUID, limit: int, session: AsyncSession) -> str:
    repo = TaskRepository(session)
    tasks = await repo.list_recent_for_user(user_id, limit=min(limit, 20))
    items = [
        {
            "id": str(t.id),
            "raw_input": t.raw_input,
            "status": t.status,
            "created_at": t.created_at.isoformat(),
        }
        for t in tasks
    ]
    return json.dumps({"tasks": items, "count": len(items)})


async def _get_task(user_id: UUID, task_id: UUID, session: AsyncSession) -> str:
    repo = TaskRepository(session)
    task = await repo.get_by_id_for_user(task_id, user_id)
    if task is None:
        return json.dumps({"error": "Task not found"})
    return json.dumps({
        "id": str(task.id),
        "raw_input": task.raw_input,
        "status": task.status,
        "intent": task.intent_json,
        "project_id": str(task.project_id) if task.project_id else None,
        "created_at": task.created_at.isoformat(),
    })


async def _create_task(
    user_id: UUID,
    description: str,
    project_id_str: str | None,
    session: AsyncSession,
) -> str:
    from app.db.models.task import Task
    from app.core.enums import TaskStatus

    project_id: UUID | None = UUID(project_id_str) if project_id_str else None
    task = Task(
        user_id=user_id,
        raw_input=description.strip(),
        status=TaskStatus.CREATED,
        project_id=project_id,
    )
    session.add(task)
    await session.flush()
    return json.dumps({
        "id": str(task.id),
        "status": task.status,
        "raw_input": task.raw_input,
        "message": "Task created. Open the Prism web app to run the pipeline.",
    })


async def _sync_workspace(user_id: UUID, path: str, session: AsyncSession) -> str:
    from app.bridge.event_handler import BridgeEventHandler
    from app.core.enums import BridgeEventType
    from app.schemas.bridge import BridgeEventRequest

    path = path.strip()
    if not path:
        return json.dumps({"error": "path is required"})

    conn_repo = ConnectionRepository(session)
    connection = await conn_repo.get_by_slug_for_user(user_id, "cursor")
    if connection is None or not connection.device_token:
        return json.dumps({"error": "Cursor bridge is not connected"})

    name = path.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1] or "Untitled"
    handler = BridgeEventHandler(session)
    project_id = await handler.handle(
        BridgeEventRequest(
            event_type=BridgeEventType.WORKSPACE_OPENED,
            device_token=connection.device_token,
            project_root=path,
            payload={"name": name, "source": "mcp_sync"},
        )
    )
    return json.dumps({
        "status": "ok",
        "project_id": str(project_id) if project_id else None,
        "path": path,
        "message": "Workspace registered with Prism. Check the dashboard Active workspace card.",
    })


async def _connection_status(user_id: UUID, session: AsyncSession) -> str:
    conn_repo = ConnectionRepository(session)
    connection = await conn_repo.get_by_slug_for_user(user_id, "cursor")
    proj_repo = ProjectRepository(session)
    projects = await proj_repo.list_for_user(user_id, limit=1)
    latest_project = projects[0] if projects else None
    return json.dumps({
        "bridge": {
            "connected": connection is not None and connection.status == "connected",
            "device_name": connection.device_name if connection else None,
            "last_seen_at": connection.last_seen_at.isoformat() if connection and connection.last_seen_at else None,
        },
        "project": {
            "id": str(latest_project.id) if latest_project else None,
            "name": latest_project.name if latest_project else None,
            "index_status": latest_project.index_status if latest_project else None,
        } if latest_project else None,
    })
