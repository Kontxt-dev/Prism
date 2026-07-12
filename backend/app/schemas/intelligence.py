from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ProjectCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    root_path: str = Field(..., min_length=1, max_length=4096)
    host_root_path: str | None = Field(default=None, max_length=4096)


class ProjectFromDeviceRequest(BaseModel):
    device_id: UUID
    name: str = Field(..., min_length=1, max_length=255)
    host_root_path: str = Field(..., min_length=1, max_length=4096)


class ProjectResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    root_path: str
    host_root_path: str | None
    device_id: UUID | None = None
    source: str
    index_mode: str = "agent_only"
    github_repo_full_name: str | None = None
    github_default_branch: str | None = None
    remote_head_sha: str | None = None
    local_ahead_count: int = 0
    index_status: str
    index_error: str | None
    merkle_root: str | None
    index_generation: int
    file_count: int
    symbol_count: int
    last_synced_at: datetime | None
    created_at: datetime
    updated_at: datetime


class ProjectStatusResponse(BaseModel):
    project_id: UUID
    index_status: str
    merkle_root: str | None
    index_generation: int
    file_count: int
    symbol_count: int
    last_synced_at: datetime | None


class AgentDeviceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    token_prefix: str
    device_token: str | None = None
    created_at: datetime


class AgentPairRequest(BaseModel):
    name: str = Field(default="Prism Agent", max_length=120)
    host_info: str | None = Field(default=None, max_length=512)


class PairingCodeResponse(BaseModel):
    code: str
    expires_at: datetime


class AgentClaimRequest(BaseModel):
    code: str = Field(..., min_length=5, max_length=16)
    hostname: str = Field(default="My Computer", max_length=255)
    agent_version: str = Field(default="1.0.0", max_length=32)
    system_info: dict | None = None


class AgentHeartbeatRequest(BaseModel):
    agent_version: str | None = Field(default=None, max_length=32)
    system_info: dict | None = None
    repos: list[dict] | None = None


class AgentHeartbeatResponse(BaseModel):
    device_id: UUID
    online: bool = True
    command: dict | None = None


class DiscoveredRepo(BaseModel):
    path: str
    name: str
    remote_url: str | None = None
    branch: str | None = None


class AgentDeviceDetailResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    token_prefix: str
    device_token: str | None = None
    hostname: str | None = None
    agent_version: str | None = None
    system_json: dict | None = None
    repos_json: list | None = None
    is_online: bool = False
    last_seen_at: datetime | None = None
    created_at: datetime


class IndexFileUpsert(BaseModel):
    path: str
    content_hash: str
    language: str | None = None
    domain: str | None = None
    content: str | None = None


class IndexFileContent(BaseModel):
    path: str
    content_hash: str
    language: str | None = None
    content: str


class IndexSymbolUpsert(BaseModel):
    symbol_id: str | None = None
    file_path: str
    kind: str
    name: str
    qualified_name: str
    start_line: int
    end_line: int
    signature: str | None = None
    docstring: str | None = None
    signature_hash: str
    summary: str | None = None


class IndexEdgeUpsert(BaseModel):
    edge_id: str | None = None
    from_symbol_id: str
    to_symbol_id: str | None = None
    to_qualified_name: str | None = None
    edge_type: str
    confidence: float = 1.0
    confidence_label: str = "extracted"


class IndexVectorUpsert(BaseModel):
    symbol_id: str
    content_hash: str
    model: str = "minilm-v1"
    vector: list[float]


class IndexRename(BaseModel):
    from_path: str
    to_path: str
    content_hash: str | None = None


class IndexBatchRequest(BaseModel):
    project_id: UUID
    merkle_root: str | None = None
    index_generation: int
    batch_seq: int = Field(..., ge=1)
    status: str
    upserts: dict | None = None
    deletes: dict | None = None
    renames: list[IndexRename] = Field(default_factory=list)
    vectors: list[IndexVectorUpsert] = Field(default_factory=list)


class IndexBatchResponse(BaseModel):
    project_id: UUID
    applied: bool
    index_generation: int
    file_count: int
    symbol_count: int
    index_status: str


class SymbolResponse(BaseModel):
    symbol_id: str
    qualified_name: str
    file_path: str
    kind: str
    name: str
    start_line: int
    end_line: int
    signature: str | None = None
    summary: str | None = None


class SymbolContextResponse(BaseModel):
    symbol: SymbolResponse | None
    callers: list[SymbolResponse]
    callees: list[SymbolResponse]
    unresolved_edges: list[dict]


class SearchHit(BaseModel):
    symbol_id: str
    qualified_name: str
    file_path: str
    start_line: int
    end_line: int
    signature: str | None = None
    summary: str | None = None
    community_id: int | None = None
    score: float | None = None
    source: str


class GodNode(BaseModel):
    symbol_id: str
    qualified_name: str
    file_path: str | None = None
    kind: str | None = None
    edge_count: int
    community_id: int | None = None


class SurprisingConnection(BaseModel):
    from_symbol_id: str
    to_symbol_id: str
    from_name: str
    to_name: str
    from_file: str | None = None
    to_file: str | None = None
    edge_type: str | None = None
    confidence_label: str | None = None
    why: str | None = None


class SuggestedQuestion(BaseModel):
    type: str
    question: str | None = None
    why: str | None = None


class CommunitySummary(BaseModel):
    community_id: int
    label: str
    symbol_count: int
    top_symbols: list[str] = Field(default_factory=list)


class GraphDiffResponse(BaseModel):
    new_symbols: list[dict] = Field(default_factory=list)
    removed_symbols: list[dict] = Field(default_factory=list)
    new_edges: list[dict] = Field(default_factory=list)
    removed_edges: list[dict] = Field(default_factory=list)
    summary: str = "no changes"


class GraphInsightsResponse(BaseModel):
    god_nodes: list[GodNode] = Field(default_factory=list)
    surprising_connections: list[SurprisingConnection] = Field(default_factory=list)
    suggested_questions: list[SuggestedQuestion] = Field(default_factory=list)
    communities: list[CommunitySummary] = Field(default_factory=list)
    graph_diff: GraphDiffResponse | None = None
    updated_at: str | None = None


class SearchResponse(BaseModel):
    query: str
    mode: str
    hits: list[SearchHit]
