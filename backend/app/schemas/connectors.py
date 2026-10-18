from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ConnectorStatus(BaseModel):
    model_config = ConfigDict(extra="ignore")

    provider: str
    configured: bool = False
    connected: bool = False
    login: str | None = None
    scopes: str | None = None
    mode: str | None = None
    webhook_configured: bool | None = None
    instance_url: str | None = None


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


class ElasticsearchConnectRequest(BaseModel):
    url: str = Field(..., min_length=8, max_length=512)
    api_key: str = Field(default="", max_length=4096)
    verify_tls: bool = True


class ElasticsearchTestRequest(BaseModel):
    url: str = Field(..., min_length=8, max_length=512)
    api_key: str = Field(default="", max_length=4096)
    verify_tls: bool = True


class ElasticsearchTestResponse(BaseModel):
    ok: bool = True
    cluster_name: str | None = None
    version: str | None = None


class ElasticsearchIndexItem(BaseModel):
    name: str
    docs: int = 0
    store_size: str | None = None
    health: str | None = None
    timestamp_field: str | None = None


class ElasticsearchConnectResponse(BaseModel):
    provider: str = "elasticsearch"
    connected: bool = True
    login: str | None = None
    cluster_identity: str | None = None


class SplunkConnectRequest(BaseModel):
    url: str = Field(..., min_length=8, max_length=512)
    token: str = Field(..., min_length=1, max_length=4096)
    verify_tls: bool = True


class SplunkTestRequest(BaseModel):
    url: str = Field(..., min_length=8, max_length=512)
    token: str = Field(..., min_length=1, max_length=4096)
    verify_tls: bool = True


class SplunkTestResponse(BaseModel):
    ok: bool = True
    server_name: str | None = None
    version: str | None = None


class SplunkIndexItem(BaseModel):
    name: str
    docs: int = 0
    datatype: str | None = None
    timestamp_field: str | None = None


class SplunkConnectResponse(BaseModel):
    provider: str = "splunk"
    connected: bool = True
    login: str | None = None
    instance_identity: str | None = None


class GrafanaConnectRequest(BaseModel):
    url: str | None = Field(default=None, max_length=512)
    api_token: str | None = Field(default=None, max_length=4096)
    verify_tls: bool = True
    webhook_only: bool = False


class GrafanaTestRequest(BaseModel):
    url: str = Field(..., min_length=8, max_length=512)
    api_token: str = Field(..., min_length=1, max_length=4096)
    verify_tls: bool = True


class GrafanaTestResponse(BaseModel):
    ok: bool = True
    org_name: str | None = None
    version: str | None = None


class GrafanaDatasourceItem(BaseModel):
    uid: str
    name: str
    type: str = ""
    is_default: bool = False
    url: str | None = None


class GrafanaDashboardItem(BaseModel):
    uid: str
    title: str
    url: str | None = None
    folder_title: str | None = None
    tags: list[str] = Field(default_factory=list)


class GrafanaConnectResponse(BaseModel):
    provider: str = "grafana"
    connected: bool = True
    login: str | None = None
    instance_identity: str | None = None
    mode: str | None = None
