from fastapi import APIRouter, Depends, status

from app.api.dependencies import (
    enforce_auth_read_rate_limit,
    enforce_auth_write_rate_limit,
    get_connection_service,
    get_current_user,
)
from app.db.models.user import User
from app.schemas.connection import (
    BridgeHeartbeatRequest,
    BridgeRegisterRequest,
    ConnectStartResponse,
    ConnectionDetailResponse,
    ConnectionListResponse,
    ConnectionState,
)
from app.services.connection_service import ConnectionService

router = APIRouter(prefix="/connections", tags=["connections"])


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


@router.post("/{connector_slug}/connect", response_model=ConnectStartResponse)
async def start_connection(
    connector_slug: str,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    connection_service: ConnectionService = Depends(get_connection_service),
) -> ConnectStartResponse:
    return await connection_service.start_connect(current_user.id, connector_slug)


@router.post("/{connector_slug}/disconnect", response_model=ConnectionDetailResponse)
async def disconnect_connection(
    connector_slug: str,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    connection_service: ConnectionService = Depends(get_connection_service),
) -> ConnectionDetailResponse:
    return await connection_service.disconnect(current_user.id, connector_slug)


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
