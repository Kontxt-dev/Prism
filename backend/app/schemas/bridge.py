from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field

from app.core.enums import BridgeEventType


class BridgeEventPayload(BaseModel):
    """Generic payload for a bridge event — contents vary by event_type."""
    data: dict[str, Any] = Field(default_factory=dict)


class BridgeEventRequest(BaseModel):
    """Single event from the Bridge CLI."""
    event_type: BridgeEventType
    device_token: str = Field(..., min_length=16, max_length=128)
    project_root: str | None = Field(default=None, description="Absolute path of the workspace on the machine")
    payload: dict[str, Any] = Field(default_factory=dict)


class BridgeEventBatchRequest(BaseModel):
    """Batch of events — Bridge can buffer and send multiple at once."""
    events: list[BridgeEventRequest] = Field(..., min_length=1, max_length=100)


class BridgeEventResponse(BaseModel):
    accepted: int
    project_id: UUID | None = None
    message: str
    index_request: dict | None = Field(
        default=None,
        description="When set, Bridge should scan host_root locally and POST /bridge/index/push",
    )
