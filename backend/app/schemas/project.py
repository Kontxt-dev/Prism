from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.core.enums import IndexStatus, ProjectSource


class ProjectConnectRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    root_path: str = Field(..., min_length=1, description="Absolute path on the user's machine")


class ProjectResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    root_path: str
    host_root_path: str | None = None
    source: ProjectSource
    index_status: str
    index_error: str | None = None
    file_count: int
    last_synced_at: datetime | None = None
    deep_scan_progress: float | None = None
    created_at: datetime
    updated_at: datetime


class ProjectListResponse(BaseModel):
    projects: list[ProjectResponse]
    count: int


class ReindexResponse(BaseModel):
    project_id: UUID
    index_status: str
    message: str


class ProjectFileResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    path: str
    language: str | None = None
    domain: str | None = None
    summary: str | None = None
    symbol_count: int | None = None
    deep_indexed: bool = False
    last_indexed_at: datetime | None = None


class RelevantFilesRequest(BaseModel):
    task: str = Field(..., min_length=1, description="Task or query to find relevant files for")
    limit: int = Field(default=15, ge=1, le=50)


class ActiveWorkspaceResponse(BaseModel):
    """Active workspace for the authenticated user's Cursor connection."""
    project_id: UUID | None = None
    project_name: str | None = None
    root_path: str | None = None
    host_root_path: str | None = None
    index_status: str | None = None
    file_count: int = 0
    index_error: str | None = None
    deep_scan_progress: float | None = None
    last_synced_at: datetime | None = None
    connected: bool = False
    hot_context: dict = Field(default_factory=dict)
    bridge_paired: bool | None = None
    workspace_source: str | None = None
    workspace_live: bool = False
    last_cursor_event_at: datetime | None = None
    last_cursor_hook: str | None = None
