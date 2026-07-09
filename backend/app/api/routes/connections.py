from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import (
    enforce_auth_read_rate_limit,
    enforce_auth_write_rate_limit,
    get_connection_service,
    get_current_user,
    get_db,
)
from app.core.logging import get_logger
from app.db.models.user import User
from app.schemas.connection import (
    BridgeHeartbeatRequest,
    BridgeRegisterRequest,
    ConnectStartResponse,
    ConnectionDetailResponse,
    ConnectionListResponse,
    ConnectionState,
    PairExchangeRequest,
    PairExchangeResponse,
    PairStartResponse,
    SyncWorkspaceRequest,
    SyncWorkspaceResponse,
)
from app.schemas.project import ActiveWorkspaceResponse
from app.services.connection_service import ConnectionService

router = APIRouter(prefix="/connections", tags=["connections"])
logger = get_logger(__name__)


# ── Connector list / detail ─────────────────────────────────────────────────

@router.get("", response_model=ConnectionListResponse)
async def list_connections(
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    current_user: User = Depends(get_current_user),
    connection_service: ConnectionService = Depends(get_connection_service),
) -> ConnectionListResponse:
    return await connection_service.list_connectors(current_user.id)


@router.get("/{connector_slug}", response_model=ConnectionDetailResponse)
async def get_connection(
    connector_slug: str,
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    current_user: User = Depends(get_current_user),
    connection_service: ConnectionService = Depends(get_connection_service),
) -> ConnectionDetailResponse:
    return await connection_service.get_connection(current_user.id, connector_slug)


# ── Pairing flow (prod: device-flow code) ───────────────────────────────────

@router.post("/{connector_slug}/pair", response_model=PairStartResponse, status_code=status.HTTP_200_OK)
async def start_pair(
    connector_slug: str,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    connection_service: ConnectionService = Depends(get_connection_service),
) -> PairStartResponse:
    """UI calls this. Returns short 8-char code to show the user."""
    return await connection_service.start_pair(current_user.id, connector_slug)


@router.post("/pair/exchange", response_model=PairExchangeResponse)
async def exchange_pair(
    body: PairExchangeRequest,
    connection_service: ConnectionService = Depends(get_connection_service),
) -> PairExchangeResponse:
    """Bridge calls this (no auth) to exchange the code for device token + MCP config."""
    return await connection_service.exchange_pair(body)


# ── Legacy start_connect ────────────────────────────────────────────────────

@router.post("/{connector_slug}/connect", response_model=ConnectStartResponse)
async def start_connection(
    connector_slug: str,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    connection_service: ConnectionService = Depends(get_connection_service),
) -> ConnectStartResponse:
    """Legacy: creates device token directly. Prefer /pair for new clients."""
    return await connection_service.start_connect(current_user.id, connector_slug)


@router.post("/{connector_slug}/disconnect", response_model=ConnectionDetailResponse)
async def disconnect_connection(
    connector_slug: str,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    connection_service: ConnectionService = Depends(get_connection_service),
) -> ConnectionDetailResponse:
    return await connection_service.disconnect(current_user.id, connector_slug)


# ── Bridge register / heartbeat (called by Bridge CLI) ──────────────────────

@router.post("/bridge/register", response_model=ConnectionDetailResponse)
async def register_bridge(
    body: BridgeRegisterRequest,
    connection_service: ConnectionService = Depends(get_connection_service),
) -> ConnectionDetailResponse:
    return await connection_service.register_bridge(body)


@router.post("/bridge/heartbeat", response_model=ConnectionState)
async def bridge_heartbeat(
    body: BridgeHeartbeatRequest,
    connection_service: ConnectionService = Depends(get_connection_service),
) -> ConnectionState:
    return await connection_service.heartbeat_bridge(body.device_token)


@router.get("/bridge/status", response_model=dict)
async def bridge_status(
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    current_user: User = Depends(get_current_user),
    connection_service: ConnectionService = Depends(get_connection_service),
) -> dict:
    return await connection_service.get_bridge_status(current_user.id)


@router.get("/cursor/workspace", response_model=ActiveWorkspaceResponse)
async def get_active_workspace(
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ActiveWorkspaceResponse:
    """Return the workspace currently active in Cursor for the authenticated user."""
    from sqlalchemy import select

    from app.db.models.project import Project
    from app.db.models.user_connection import UserConnection

    # Find the cursor connection with an active project
    stmt = select(UserConnection).where(
        UserConnection.user_id == current_user.id,
        UserConnection.connector_slug == "cursor",
    )
    result = await db.execute(stmt)
    conn = result.scalar_one_or_none()

    if conn is None or conn.active_project_id is None:
        return ActiveWorkspaceResponse(
            connected=conn is not None,
            bridge_paired=conn is not None and conn.status == ConnectionStatus.CONNECTED,
        )

    proj_stmt = select(Project).where(Project.id == conn.active_project_id)
    proj_result = await db.execute(proj_stmt)
    project = proj_result.scalar_one_or_none()

    if project is None:
        return ActiveWorkspaceResponse(
            connected=True,
            bridge_paired=conn.status == ConnectionStatus.CONNECTED,
        )

    from app.bridge.event_handler import _workspace_is_live
    from app.core.enums import ConnectionStatus
    from app.sync.hot_cache import get_hot_context

    hot_ctx = await get_hot_context(project.id)
    stack = project.stack_json or {}
    workspace_source = stack.get("workspace_source")
    last_cursor_raw = stack.get("last_cursor_event_at")
    last_cursor_at: datetime | None = None
    if last_cursor_raw:
        try:
            last_cursor_at = datetime.fromisoformat(str(last_cursor_raw).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            last_cursor_at = None

    return ActiveWorkspaceResponse(
        project_id=project.id,
        project_name=project.name,
        root_path=project.root_path,
        host_root_path=project.host_root_path,
        index_status=project.index_status,
        file_count=project.file_count,
        index_error=project.index_error,
        deep_scan_progress=project.deep_scan_progress,
        last_synced_at=project.last_synced_at,
        connected=True,
        hot_context=hot_ctx,
        bridge_paired=conn.status == ConnectionStatus.CONNECTED,
        workspace_source=workspace_source,
        workspace_live=_workspace_is_live(stack),
        last_cursor_event_at=last_cursor_at,
        last_cursor_hook=stack.get("last_cursor_hook"),
    )


@router.post("/cursor/sync-workspace", response_model=SyncWorkspaceResponse)
async def sync_cursor_workspace(
    body: SyncWorkspaceRequest,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> SyncWorkspaceResponse:
    """Register the user's Cursor project folder (web UI alternative to bridge sync-workspace)."""
    from app.bridge.event_handler import BridgeEventHandler
    from app.core.enums import BridgeEventType
    from app.core.exceptions import NotFoundError, ValidationError
    from app.repositories.connection_repository import ConnectionRepository
    from app.schemas.bridge import BridgeEventRequest

    path = body.path.strip()
    if not path:
        raise ValidationError("path is required")

    conn_repo = ConnectionRepository(db)
    connection = await conn_repo.get_by_slug_for_user(current_user.id, "cursor")
    if connection is None or not connection.device_token:
        raise NotFoundError("Cursor connection", current_user.id)

    name = path.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1] or "Untitled"
    logger.info(
        "connection.workspace_sync",
        user_id=str(current_user.id),
        path=path,
        source="web_sync",
    )
    handler = BridgeEventHandler(db)
    project_id = await handler.handle(
        BridgeEventRequest(
            event_type=BridgeEventType.WORKSPACE_OPENED,
            device_token=connection.device_token,
            project_root=path,
            payload={"name": name, "source": "web_sync"},
        )
    )
    await db.commit()

    return SyncWorkspaceResponse(
        project_id=project_id,
        path=path,
        message="Workspace registered. Indexing will start shortly.",
    )
