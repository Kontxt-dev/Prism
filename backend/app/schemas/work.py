from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class JiraAuthorizeResponse(BaseModel):
    authorize_url: str


class JiraSiteItem(BaseModel):
    id: str
    name: str | None = None
    url: str | None = None


class JiraProjectItem(BaseModel):
    id: str | None = None
    key: str
    name: str | None = None
    project_type: str | None = None


class NotionAuthorizeResponse(BaseModel):
    authorize_url: str


class NotionWorkspaceItem(BaseModel):
    id: str | None = None
    name: str | None = None
    url: str | None = None


class NotionPageItem(BaseModel):
    id: str | None = None
    title: str | None = None
    url: str | None = None
    last_edited_time: str | None = None


class CreateProjectBindingRequest(BaseModel):
    provider: str = Field(default="jira", max_length=32)
    external_workspace_id: str = Field(..., min_length=1, max_length=128)
    external_resource_id: str = Field(..., min_length=1, max_length=128)
    site_url: str | None = Field(default=None, max_length=512)
    site_name: str | None = Field(default=None, max_length=255)
    # Optional provider-specific metadata (e.g. Notion work database IDs).
    external_meta: dict[str, Any] | None = None
    notion_work_databases: list[str] | None = None
    # Elasticsearch / Splunk field map (and other provider-specific meta).
    field_map: dict[str, Any] | None = None
    kibana_url: str | None = Field(default=None, max_length=512)
    min_level: str | None = Field(default=None, max_length=32)
    sourcetype: str | None = Field(default=None, max_length=128)


class NotionDatabaseItem(BaseModel):
    id: str
    title: str | None = None
    url: str | None = None



class ProjectBindingResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    project_id: UUID
    provider: str
    external_workspace_id: str
    external_resource_id: str
    external_meta_json: dict[str, Any] | None = None
    sync_status: str
    sync_stage: str | None = None
    sync_progress_completed: int | None = None
    sync_progress_total: int | None = None
    entity_count: int
    last_synced_at: datetime | None = None
    last_error: str | None = None
    is_active: bool


class WorkEntitySummary(BaseModel):
    id: UUID
    external_id: str
    title: str | None = None
    status: str | None = None
    entity_type: str
    external_url: str | None = None


class WorkItemListResponse(BaseModel):
    items: list[WorkEntitySummary]
    total: int
    limit: int
    offset: int


class ContextSnapshotResponse(BaseModel):
    project_id: str
    work_key: str
    work_context: dict[str, Any]
    inferred_context: list[dict[str, Any]]
    code_targets: list[dict[str, Any]]
    related_tests: list[dict[str, Any]]
    gaps: list[str]
    contradictions: list[str] = Field(default_factory=list)
    context_incomplete: bool
    overall_confidence: float
    pending_relations: list[dict[str, Any]] = Field(default_factory=list)
    timeline: list[dict[str, Any]] = Field(default_factory=list)


class ConfirmRelationRequest(BaseModel):
    relation_id: UUID


class RejectRelationRequest(BaseModel):
    relation_id: UUID


class DevArtifactFeedbackRequest(BaseModel):
    issue_key: str = Field(..., min_length=3, max_length=32)
    changed_files: list[str] = Field(default_factory=list)
    artifact_type: str = Field(default="commit", max_length=32)
    artifact_id: str = Field(default="", max_length=255)
