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


class ConnectorWithState(BaseModel):
    connector: ConnectorInfo
    connection: ConnectionState | None = None


class ConnectionListResponse(BaseModel):
    connectors: list[ConnectorWithState]
    connected_count: int


class ConnectionDetailResponse(BaseModel):
    connector: ConnectorInfo
    connection: ConnectionState | None = None


class ConnectStartResponse(BaseModel):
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
