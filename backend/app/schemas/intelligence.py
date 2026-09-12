from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

if TYPE_CHECKING:
    from app.db.models.project import Project


class ProjectCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    root_path: str = Field(..., min_length=1, max_length=4096)
    host_root_path: str | None = Field(default=None, max_length=4096)


class ProjectFromDeviceRequest(BaseModel):
    device_id: UUID
    name: str = Field(..., min_length=1, max_length=255)
    host_root_path: str = Field(..., min_length=1, max_length=4096)
    remote_url: str | None = Field(default=None, max_length=4096)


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
    enrichment_total: int = 0
    enrichment_completed: int = 0
    enrichment_stage: str | None = None
    enrichment_heartbeat_at: datetime | None = None
    enrichment_offset: int = 0
    semantic_lag: int = 0
    index_cancelled_at: datetime | None = None
    index_cancel_reason: str | None = None
    last_synced_at: datetime | None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_project(cls, project: Project) -> ProjectResponse:
        """Map a loaded Project ORM row without triggering async lazy loads."""
        return cls(
            id=project.id,
            name=project.name,
            root_path=project.root_path,
            host_root_path=project.host_root_path,
            device_id=project.device_id,
            source=project.source,
            index_mode=project.index_mode,
            github_repo_full_name=project.github_repo_full_name,
            github_default_branch=project.github_default_branch,
            remote_head_sha=project.remote_head_sha,
            local_ahead_count=project.local_ahead_count,
            index_status=project.index_status,
            index_error=project.index_error,
            merkle_root=project.merkle_root,
            index_generation=project.index_generation,
            file_count=project.file_count,
            symbol_count=project.symbol_count,
            enrichment_total=project.enrichment_total,
            enrichment_completed=project.enrichment_completed,
            enrichment_stage=project.enrichment_stage,
            enrichment_heartbeat_at=project.enrichment_heartbeat_at,
            enrichment_offset=project.enrichment_offset,
            semantic_lag=project.semantic_lag,
            index_cancelled_at=project.index_cancelled_at,
            index_cancel_reason=project.index_cancel_reason,
            last_synced_at=project.last_synced_at,
            created_at=project.created_at,
            updated_at=project.updated_at,
        )


class ProjectStatusResponse(BaseModel):
    project_id: UUID
    index_status: str
    merkle_root: str | None
    index_generation: int
    file_count: int
    symbol_count: int
    enrichment_total: int = 0
    enrichment_completed: int = 0
    enrichment_stage: str | None = None
    enrichment_heartbeat_at: datetime | None = None
    enrichment_offset: int = 0
    semantic_lag: int = 0
    index_cancelled_at: datetime | None = None
    index_cancel_reason: str | None = None
    last_synced_at: datetime | None
    manifests: list[dict[str, Any]] | None = None


class LanguageCapabilityItem(BaseModel):
    language: str
    tier: str
    parser_available: bool
    scip_supported: bool
    notes: str = ""
    file_count: int = 0
    symbol_count: int = 0
    symbol_span_coverage: float = 0.0
    line_coverage: float | None = None
    covered_non_empty_lines: int = 0
    non_empty_lines: int = 0
    parse_error_estimate: int = 0


class LanguageCapabilitiesResponse(BaseModel):
    project_id: UUID
    languages: list[LanguageCapabilityItem]
    registry: list[LanguageCapabilityItem] = Field(default_factory=list)
    precise: dict[str, int] = Field(default_factory=dict)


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


class AgentIndexFailureRequest(BaseModel):
    project_id: UUID
    error: str = Field(..., min_length=1, max_length=4096)


class AgentIndexCompleteRequest(BaseModel):
    project_id: UUID
    index_generation: int
    merkle_root: str | None = None
    batch_seq: int | None = None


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
    has_more: bool = False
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
    symbol_id: str | None = None
    qualified_name: str | None = None
    file_path: str | None = None
    start_line: int | None = None
    end_line: int | None = None
    signature: str | None = None
    summary: str | None = None
    community_id: int | None = None
    score: float | None = None
    source: str
    query_class: str | None = None
    match_channels: list[str] | None = None
    chunk_id: str | None = None
    chunk_kind: str | None = None
    chunk_start_line: int | None = None
    chunk_end_line: int | None = None
    chunk_text: str | None = None
    evidence_id: str | None = None
    evidence_json: dict[str, Any] | None = None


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
    query_class: str | None = None
    hits: list[SearchHit]


class RepoMapFile(BaseModel):
    file_path: str
    score: float


class RepoMapSymbol(BaseModel):
    symbol_id: str
    qualified_name: str | None = None
    file_path: str | None = None
    kind: str | None = None
    score: float


class RepoMapResponse(BaseModel):
    files: list[RepoMapFile] = Field(default_factory=list)
    symbols: list[RepoMapSymbol] = Field(default_factory=list)
    seed_count: int = 0


class OverlayStatusResponse(BaseModel):
    overlay_project_id: UUID | None = None
    parent_project_id: UUID | None = None
    status: str
    ahead_count: int = 0
    last_synced_at: datetime | None = None
    enrichment_total: int | None = None
    enrichment_completed: int | None = None
    file_count: int | None = None
    index_status: str | None = None
