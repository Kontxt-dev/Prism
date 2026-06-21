from datetime import datetime
from uuid import UUID

from pydantic import BaseModel

from app.core.enums import ApprovalMode, NodeStatus, NodeType, RunStatus
from app.db.models.pipeline import PromptNode, PromptRun
from app.schemas.scope_policy import ScopePolicy


class PromptRunCreateRequest(BaseModel):
    approval_mode: ApprovalMode | None = None
    session_id: UUID | None = None
    graph_json: dict | None = None


class PromptRunResponse(BaseModel):
    id: UUID
    task_id: UUID
    user_id: UUID
    status: RunStatus
    approval_mode: ApprovalMode
    scope_policy: ScopePolicy | None
    graph_json: dict | None
    error_message: str | None
    approved_at: datetime | None
    completed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class PromptNodeResponse(BaseModel):
    id: UUID
    run_id: UUID
    node_key: str
    name: str | None
    node_type: NodeType | None
    original_prompt: str | None
    optimized_prompt: str | None
    target_files: list[str]
    model: str | None
    result_text: str | None
    quality_score: float | None
    tokens_used: int | None
    latency_ms: int | None
    status: NodeStatus
    exec_order: int | None
    error_message: str | None
    created_at: datetime
    updated_at: datetime


def build_prompt_run_response(run: PromptRun) -> PromptRunResponse:
    scope_policy = None
    if run.scope_policy_json is not None:
        scope_policy = ScopePolicy.model_validate(run.scope_policy_json)

    return PromptRunResponse(
        id=run.id,
        task_id=run.task_id,
        user_id=run.user_id,
        status=RunStatus(run.status),
        approval_mode=ApprovalMode(run.approval_mode),
        scope_policy=scope_policy,
        graph_json=run.graph_json,
        error_message=run.error_message,
        approved_at=run.approved_at,
        completed_at=run.completed_at,
        created_at=run.created_at,
        updated_at=run.updated_at,
    )


def build_prompt_node_response(node: PromptNode) -> PromptNodeResponse:
    quality_score = float(node.quality_score) if node.quality_score is not None else None
    node_type = NodeType(node.node_type) if node.node_type is not None else None

    return PromptNodeResponse(
        id=node.id,
        run_id=node.run_id,
        node_key=node.node_key,
        name=node.name,
        node_type=node_type,
        original_prompt=node.original_prompt,
        optimized_prompt=node.optimized_prompt,
        target_files=list(node.target_files or []),
        model=node.model,
        result_text=node.result_text,
        quality_score=quality_score,
        tokens_used=node.tokens_used,
        latency_ms=node.latency_ms,
        status=NodeStatus(node.status),
        exec_order=node.exec_order,
        error_message=node.error_message,
        created_at=node.created_at,
        updated_at=node.updated_at,
    )
