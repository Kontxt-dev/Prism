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


class ConnectorWithState(BaseModel):
    connector: ConnectorInfo
    connection: ConnectionState | None = None


class ConnectionListResponse(BaseModel):
    connectors: list[ConnectorWithState]
    connected_count: int


class ConnectionDetailResponse(BaseModel):
    connector: ConnectorInfo
    connection: ConnectionState | None = None


# ── Pairing flow ────────────────────────────────────────────────────────────


class PairStartResponse(BaseModel):
    """Returned when UI initiates pairing — shows code to user."""
    pairing_code: str          # e.g. "ABCD-1234"
    expires_in_seconds: int    # time until code expires (900 = 15 min)
    connector_slug: str = "cursor"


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
