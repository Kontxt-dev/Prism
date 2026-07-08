"""Schemas for bridge-assisted remote indexing."""

from uuid import UUID

from pydantic import BaseModel, Field, model_validator


class RemoteFileEntry(BaseModel):
    path: str = Field(..., min_length=1, description="Relative path using forward slashes")
    language: str | None = None
    content_hash: str = Field(..., min_length=64, max_length=64)
    content_b64: str | None = Field(
        default=None,
        description="Base64-encoded file content (required for indexing stages 2-4)",
    )


class BridgeIndexPushRequest(BaseModel):
    device_token: str = Field(..., min_length=16, max_length=128)
    project_id: UUID
    host_root: str = Field(..., min_length=1)
    files: list[RemoteFileEntry] = Field(default_factory=list, max_length=200)
    deleted_paths: list[str] = Field(default_factory=list, max_length=200)
    batch_index: int = Field(default=0, ge=0)
    total_batches: int | None = Field(default=None, ge=1)
    done: bool = False
    deep: bool = False

    @model_validator(mode="after")
    def _validate_files_nonempty_unless_done(self) -> "BridgeIndexPushRequest":
        if not self.files and not self.deleted_paths and not self.done:
            raise ValueError("files must be non-empty unless done=true or deleted_paths provided")
        return self


class BridgeIndexPushResponse(BaseModel):
    accepted: int
    project_id: UUID
    file_count: int
    index_status: str
    message: str


class BridgeIndexErrorRequest(BaseModel):
    device_token: str = Field(..., min_length=16, max_length=128)
    project_id: UUID
    message: str = Field(..., min_length=1, max_length=4000)


class BridgeIndexRequest(BaseModel):
    """Returned to Bridge when a project needs remote indexing."""

    project_id: UUID
    host_root: str
    deep: bool = False
