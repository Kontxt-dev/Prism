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
    source: ProjectSource
    index_status: IndexStatus
    index_error: str | None = None
    file_count: int
    last_synced_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class ProjectListResponse(BaseModel):
    projects: list[ProjectResponse]
    count: int


class ReindexResponse(BaseModel):
    project_id: UUID
    index_status: IndexStatus
    message: str


class ProjectFileResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    path: str
    language: str | None = None
    summary: str | None = None
    symbol_count: int | None = None
    last_indexed_at: datetime | None = None


class RelevantFilesRequest(BaseModel):
    task: str = Field(..., min_length=1, description="Task or query to find relevant files for")
    limit: int = Field(default=15, ge=1, le=50)
