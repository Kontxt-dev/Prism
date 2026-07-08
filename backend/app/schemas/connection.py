from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.core.enums import ConnectionStatus, ConnectorAvailability, ConnectorCategory


class ConnectorInfo(BaseModel):
    slug: str
    name: str
    description: str
    category: ConnectorCategory
    availability: ConnectorAvailability
    requires_bridge: bool = False


class ConnectionState(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    connector_slug: str
    status: ConnectionStatus
    device_name: str | None = None
    last_seen_at: datetime | None = None
    connected_at: datetime | None = None
    error_message: str | None = None
    project_id: UUID | None = None
    index_requests: list[dict] = Field(default_factory=list)


class ConnectorWithState(BaseModel):
    connector: ConnectorInfo
    connection: ConnectionState | None = None


class ConnectionListResponse(BaseModel):
    connectors: list[ConnectorWithState]
    connected_count: int


class ConnectionDetailResponse(BaseModel):
    connector: ConnectorInfo
    connection: ConnectionState | None = None


class SyncWorkspaceRequest(BaseModel):
    """Register the Cursor project folder with Prism (same as prism_sync_workspace MCP tool)."""
    path: str = Field(..., min_length=1, max_length=4096)


class SyncWorkspaceResponse(BaseModel):
    project_id: UUID | None = None
    path: str
    message: str


# ── Pairing flow ────────────────────────────────────────────────────────────


class PairStartResponse(BaseModel):
    """Returned when UI initiates pairing — drives one-click Connect flow."""
    pairing_code: str
    expires_in_seconds: int
    connector_slug: str = "cursor"
    api_url: str
    local_pair_url: str
    deep_link_url: str
    download_url: str
    bootstrap_sh_url: str
    bootstrap_bat_url: str
    bootstrap_command_url: str


class PairExchangeRequest(BaseModel):
    """Bridge calls this to swap the pairing code for a device token."""
    pairing_code: str = Field(..., min_length=9, max_length=9)
    device_name: str = Field(..., min_length=1, max_length=255)
    connector_slug: str = Field(default="cursor", max_length=64)


class PairExchangeResponse(BaseModel):
    device_token: str
    mcp_config: dict
    api_url: str


# ── Legacy Bridge register / heartbeat (kept for CLI v0) ────────────────────


class ConnectStartResponse(BaseModel):
    """Legacy — used by CLI register mode; prefer pairing flow."""
    connector_slug: str
    status: ConnectionStatus
    device_token: str
    bridge_url: str
    mcp_config_hint: dict[str, str] = Field(default_factory=dict)


class BridgeRegisterRequest(BaseModel):
    device_token: str = Field(..., min_length=16, max_length=128)
    device_name: str = Field(..., min_length=1, max_length=255)
    connector_slug: str = Field(default="cursor", max_length=64)


class BridgeHeartbeatRequest(BaseModel):
    device_token: str = Field(..., min_length=16, max_length=128)
