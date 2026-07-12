from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ConnectorStatus(BaseModel):
    provider: str
    configured: bool = False
    connected: bool = False
    login: str | None = None
    scopes: str | None = None


class GitHubAuthorizeResponse(BaseModel):
    authorize_url: str


class GitHubRepoItem(BaseModel):
    id: int
    full_name: str
    name: str
    owner: str
    private: bool = False
    default_branch: str = "main"
    html_url: str | None = None
    clone_url: str | None = None
    updated_at: str | None = None


class GitHubConnectRequest(BaseModel):
    repo_full_name: str = Field(..., min_length=3, max_length=255)
    branch: str | None = Field(default=None, max_length=120)
    name: str | None = Field(default=None, max_length=255)
    device_id: UUID | None = None


class LinkAgentRequest(BaseModel):
    device_id: UUID
    host_root_path: str = Field(..., min_length=1, max_length=4096)
