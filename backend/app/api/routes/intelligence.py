from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, WebSocket, WebSocketDisconnect, status

from app.api.dependencies import enforce_auth_read_rate_limit, enforce_auth_write_rate_limit, get_current_user, get_db
from app.core.enums import IndexStatus, ProjectSource
from app.core.paths import normalize_agent_host_path
from app.api.intelligence_dependencies import (
    get_agent_device_service,
    get_agent_user,
    get_current_agent_device,
    get_project_service,
    get_query_service,
)
from app.db.models.agent_device import AgentDevice
from app.db.models.user import User
from app.core.exceptions import NotFoundError
from app.schemas.intelligence import (
    AgentClaimRequest,
    AgentDeviceDetailResponse,
    AgentDeviceResponse,
    AgentHeartbeatRequest,
    AgentHeartbeatResponse,
    AgentIndexCompleteRequest,
    AgentIndexFailureRequest,
    AgentPairRequest,
    IndexBatchRequest,
    IndexBatchResponse,
    OverlayStatusResponse,
    PairingCodeResponse,
    ProjectCreateRequest,
    ProjectFromDeviceRequest,
    ProjectResponse,
    ProjectStatusResponse,
    SearchHit,
    SearchResponse,
    SymbolContextResponse,
    SymbolResponse,
    GraphInsightsResponse,
    GraphDiffResponse,
    CommunitySummary,
    LanguageCapabilitiesResponse,
    RepoMapResponse,
)
from app.services.agent_device_service import AgentDeviceService
from app.services.project_service import ProjectService
from app.index.structural_queue import enqueue_structural_batch, mark_structural_upload_complete
from app.intelligence.services import QueryService
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter(prefix="/registry", tags=["registry"])
agent_router = APIRouter(prefix="/agent", tags=["agent"])
intelligence_router = APIRouter(prefix="/intelligence", tags=["intelligence"])


@router.post("/projects", response_model=ProjectResponse, status_code=status.HTTP_201_CREATED)
async def connect_project(
    body: ProjectCreateRequest,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    project_service: ProjectService = Depends(get_project_service),
) -> ProjectResponse:
    project = await project_service.create_project(
        user_id=current_user.id,
        name=body.name,
        root_path=body.root_path,
        host_root_path=body.host_root_path,
        source=ProjectSource.MANUAL,
    )
    return ProjectResponse.model_validate(project)


@router.get("/projects", response_model=list[ProjectResponse])
async def list_projects(
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    current_user: User = Depends(get_current_user),
    project_service: ProjectService = Depends(get_project_service),
) -> list[ProjectResponse]:
    projects = await project_service.list_for_user(current_user.id)
    return [ProjectResponse.model_validate(p) for p in projects]


@router.get("/projects/{project_id}", response_model=ProjectResponse)
async def get_project(
    project_id: UUID,
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    current_user: User = Depends(get_current_user),
    project_service: ProjectService = Depends(get_project_service),
) -> ProjectResponse:
    project = await project_service.get_for_user(current_user.id, project_id)
    return ProjectResponse.model_validate(project)


@router.get("/projects/{project_id}/status", response_model=ProjectStatusResponse)
async def get_project_status(
    project_id: UUID,
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    current_user: User = Depends(get_current_user),
    project_service: ProjectService = Depends(get_project_service),
    query_service: QueryService = Depends(get_query_service),
) -> ProjectStatusResponse:
    project = await project_service.get_for_user(current_user.id, project_id)
    intel = query_service.get_status(project_id)
    return ProjectStatusResponse(
        project_id=project.id,
        index_status=project.index_status,
        merkle_root=project.merkle_root or (intel or {}).get("merkle_root"),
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
        manifests=(intel or {}).get("manifests"),
    )


def _overlay_status_payload(overlay, overlay_project=None) -> OverlayStatusResponse:
    return OverlayStatusResponse(
        overlay_project_id=overlay.overlay_project_id,
        parent_project_id=overlay.parent_project_id,
        status=overlay.status or "idle",
        ahead_count=int(overlay.ahead_count or 0),
        last_synced_at=overlay.last_synced_at or getattr(overlay_project, "last_synced_at", None),
        enrichment_total=overlay.enrichment_total
        if overlay.enrichment_total is not None
        else getattr(overlay_project, "enrichment_total", None),
        enrichment_completed=overlay.enrichment_completed
        if overlay.enrichment_completed is not None
        else getattr(overlay_project, "enrichment_completed", None),
        file_count=getattr(overlay_project, "file_count", None),
        index_status=getattr(overlay_project, "index_status", None),
    )


@router.post(
    "/projects/{project_id}/overlay",
    response_model=OverlayStatusResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_project_overlay(
    project_id: UUID,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    project_service: ProjectService = Depends(get_project_service),
) -> OverlayStatusResponse:
    overlay = await project_service.ensure_overlay(current_user.id, project_id)
    overlay_project = await project_service._projects.get_by_id(overlay.overlay_project_id)
    return _overlay_status_payload(overlay, overlay_project)


@router.get("/projects/{project_id}/overlay/status", response_model=OverlayStatusResponse)
async def get_project_overlay_status(
    project_id: UUID,
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    current_user: User = Depends(get_current_user),
    project_service: ProjectService = Depends(get_project_service),
) -> OverlayStatusResponse:
    overlay = await project_service.get_overlay(current_user.id, project_id)
    if overlay is None:
        return OverlayStatusResponse(status="none")
    overlay_project = await project_service._projects.get_by_id(overlay.overlay_project_id)
    return _overlay_status_payload(overlay, overlay_project)


@router.post("/projects/from-device", response_model=ProjectResponse, status_code=status.HTTP_201_CREATED)
async def connect_project_from_device(
    body: ProjectFromDeviceRequest,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    project_service: ProjectService = Depends(get_project_service),
    device_service: AgentDeviceService = Depends(get_agent_device_service),
) -> ProjectResponse:
    device = await device_service.get_for_user(current_user.id, body.device_id)
    project = await project_service.create_project_from_device(
        user_id=current_user.id,
        device_id=device.id,
        name=body.name,
        host_root_path=body.host_root_path,
        remote_url=body.remote_url,
    )
    await device_service.queue_index_command(
        device_id=device.id,
        project_id=project.id,
        root_path=normalize_agent_host_path(body.host_root_path),
    )
    device.last_project_id = project.id
    return ProjectResponse.model_validate(project)


@router.delete("/projects/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_project(
    project_id: UUID,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    project_service: ProjectService = Depends(get_project_service),
) -> None:
    await project_service.delete_project(current_user.id, project_id)


@router.post("/projects/{project_id}/reindex", response_model=ProjectResponse)
async def reindex_project(
    project_id: UUID,
    background_tasks: BackgroundTasks,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    project_service: ProjectService = Depends(get_project_service),
    device_service: AgentDeviceService = Depends(get_agent_device_service),
) -> ProjectResponse:
    return await project_service.reindex_for_user(
        current_user.id,
        project_id,
        device_service=device_service,
        background_tasks=background_tasks,
    )


@router.post("/projects/{project_id}/reenrich-context", response_model=ProjectResponse)
async def reenrich_project_context(
    project_id: UUID,
    force: bool = False,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    project_service: ProjectService = Depends(get_project_service),
) -> ProjectResponse:
    """Re-run chunk-context LLM enrichment + chunk re-embed without a full structural scan."""
    return await project_service.reenrich_context_for_user(
        current_user.id, project_id, force=force
    )


@router.post("/projects/{project_id}/cancel", response_model=ProjectResponse)
async def cancel_project_index(
    project_id: UUID,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    project_service: ProjectService = Depends(get_project_service),
    device_service: AgentDeviceService = Depends(get_agent_device_service),
) -> ProjectResponse:
    return await project_service.cancel_indexing(
        user_id=current_user.id,
        project_id=project_id,
        device_service=device_service,
    )


@agent_router.post("/pairing-code", response_model=PairingCodeResponse)
async def create_pairing_code(
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    device_service: AgentDeviceService = Depends(get_agent_device_service),
) -> PairingCodeResponse:
    code, expires_at = await device_service.create_pairing_code(current_user.id)
    return PairingCodeResponse(code=code, expires_at=expires_at)


@agent_router.post("/pair/claim", response_model=AgentDeviceResponse, status_code=status.HTTP_201_CREATED)
async def claim_pairing_code(
    body: AgentClaimRequest,
    device_service: AgentDeviceService = Depends(get_agent_device_service),
) -> AgentDeviceResponse:
    device, token = await device_service.claim_pairing_code(
        code=body.code,
        hostname=body.hostname,
        agent_version=body.agent_version,
        system_info=body.system_info,
    )
    response = AgentDeviceResponse.model_validate(device)
    return response.model_copy(update={"device_token": token})


@agent_router.get("/devices", response_model=list[AgentDeviceDetailResponse])
async def list_agent_devices(
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    current_user: User = Depends(get_current_user),
    device_service: AgentDeviceService = Depends(get_agent_device_service),
) -> list[AgentDeviceDetailResponse]:
    devices = await device_service.list_for_user(current_user.id)
    return [_device_detail(device_service, device) for device in devices]


@agent_router.get("/devices/{device_id}", response_model=AgentDeviceDetailResponse)
async def get_agent_device(
    device_id: UUID,
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    current_user: User = Depends(get_current_user),
    device_service: AgentDeviceService = Depends(get_agent_device_service),
) -> AgentDeviceDetailResponse:
    device = await device_service.get_for_user(current_user.id, device_id)
    return _device_detail(device_service, device)


@agent_router.delete("/devices/{device_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_agent_device(
    device_id: UUID,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    device_service: AgentDeviceService = Depends(get_agent_device_service),
) -> None:
    await device_service.revoke_device(current_user.id, device_id)


@agent_router.post("/heartbeat", response_model=AgentHeartbeatResponse)
async def agent_heartbeat(
    body: AgentHeartbeatRequest,
    device: AgentDevice = Depends(get_current_agent_device),
    device_service: AgentDeviceService = Depends(get_agent_device_service),
    project_service: ProjectService = Depends(get_project_service),
    _db: AsyncSession = Depends(get_db),
) -> AgentHeartbeatResponse:
    await device_service.heartbeat(
        device,
        system_info=body.system_info,
        repos=body.repos,
        agent_version=body.agent_version,
    )
    host_root = None
    if body.repos:
        for repo in body.repos:
            if repo.get("path"):
                host_root = repo["path"]
                break
    linked = await project_service.try_auto_link_device(
        user_id=device.user_id,
        device_id=device.id,
        repos=body.repos,
        host_root_path=host_root,
    )
    command = await device_service.pop_pending_command(device.id)
    if command is None and linked is not None:
        project = await project_service.get_for_user(device.user_id, linked)
        local_root = host_root
        repo_name = (getattr(project, "github_repo_full_name", None) or "").lower()
        if body.repos and repo_name:
            for repo in body.repos:
                remote = (repo.get("remote_url") or "").lower().replace(
                    "git@github.com:", "https://github.com/"
                )
                if repo_name in remote and repo.get("path"):
                    local_root = repo["path"]
                    break
        command = {
            "action": "index",
            "project_id": str(linked),
            "root_path": normalize_agent_host_path(
                local_root or project.host_root_path or project.root_path
            ),
        }
    return AgentHeartbeatResponse(device_id=device.id, online=True, command=command)


@agent_router.websocket("/ws")
async def agent_ws(
    websocket: WebSocket,
    device_service: AgentDeviceService = Depends(get_agent_device_service),
    session: AsyncSession = Depends(get_db),
) -> None:
    """Live RPC channel: backend asks a connected agent to read/list files now.

    The agent never initiates a request here — it only ever sends replies to
    requests the backend pushed, so the receive loop below just routes each
    incoming message to the pending future waiting on its `id`.
    """
    from app.config import settings
    from app.services.agent_connection_registry import get_agent_registry
    from app.services.agent_rpc_client import AgentOfflineError

    if not settings.agent_ws_enabled:
        await websocket.close(code=4404)
        return

    auth_header = websocket.headers.get("authorization", "")
    token = auth_header[7:] if auth_header.lower().startswith("bearer ") else ""
    if not token:
        await websocket.close(code=4401)
        return
    try:
        device = await device_service.authenticate(token)
        await session.commit()
    except Exception:
        await websocket.close(code=4401)
        return

    await websocket.accept()
    registry = get_agent_registry()
    conn = registry.register(device.id, websocket)
    try:
        while True:
            message = await websocket.receive_json()
            request_id = message.get("id")
            if request_id:
                conn.resolve(request_id, message)
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        registry.unregister(device.id)
        conn.fail_all(AgentOfflineError("Agent disconnected"))


@agent_router.get("/projects/{project_id}/remote-hashes")
async def get_remote_hashes(
    project_id: UUID,
    device: AgentDevice = Depends(get_current_agent_device),
    agent_user: User = Depends(get_agent_user),
    project_service: ProjectService = Depends(get_project_service),
) -> dict[str, str]:
    return await project_service.remote_hashes_for_agent(agent_user.id, project_id)


@agent_router.post("/pair", response_model=AgentDeviceResponse, status_code=status.HTTP_201_CREATED)
async def pair_agent(
    body: AgentPairRequest,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    device_service: AgentDeviceService = Depends(get_agent_device_service),
) -> AgentDeviceResponse:
    device, token = await device_service.pair_device(
        user_id=current_user.id,
        name=body.name,
        host_info=body.host_info,
    )
    response = AgentDeviceResponse.model_validate(device)
    return response.model_copy(update={"device_token": token})


@agent_router.post("/index/batch", response_model=IndexBatchResponse, status_code=status.HTTP_202_ACCEPTED)
async def ingest_index_batch(
    body: IndexBatchRequest,
    device: AgentDevice = Depends(get_current_agent_device),
    agent_user: User = Depends(get_agent_user),
    project_service: ProjectService = Depends(get_project_service),
) -> IndexBatchResponse:
    target_project_id = await project_service.resolve_agent_index_project_id(
        agent_user.id, body.project_id
    )
    project = await project_service.mark_agent_batch_queued(
        user_id=agent_user.id,
        project_id=target_project_id,
        index_generation=body.index_generation,
        merkle_root=body.merkle_root,
    )
    batch_payload = body.model_dump(mode="json")
    batch_payload["project_id"] = str(target_project_id)
    if project.index_status != IndexStatus.CANCELLED.value:
        await enqueue_structural_batch(
            user_id=agent_user.id,
            project_id=target_project_id,
            batch=batch_payload,
        )
    device.last_project_id = project.id
    return IndexBatchResponse(
        project_id=project.id,
        applied=project.index_status != IndexStatus.CANCELLED.value,
        index_generation=body.index_generation,
        file_count=project.file_count,
        symbol_count=project.symbol_count,
        index_status=project.index_status,
    )


@agent_router.post("/index/failure", response_model=ProjectStatusResponse)
async def report_agent_index_failure(
    body: AgentIndexFailureRequest,
    device: AgentDevice = Depends(get_current_agent_device),
    agent_user: User = Depends(get_agent_user),
    project_service: ProjectService = Depends(get_project_service),
) -> ProjectStatusResponse:
    target_project_id = await project_service.resolve_agent_index_project_id(
        agent_user.id, body.project_id
    )
    project = await project_service.report_agent_index_failure(
        user_id=agent_user.id,
        project_id=target_project_id,
        error=body.error,
    )
    if getattr(project, "is_overlay", False):
        await project_service.mark_overlay_row_status(project.id, status="failed")
    device.last_project_id = project.id
    return ProjectStatusResponse(
        project_id=project.id,
        index_status=project.index_status,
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
    )


@agent_router.post("/index/complete", response_model=ProjectStatusResponse)
async def complete_agent_index(
    body: AgentIndexCompleteRequest,
    device: AgentDevice = Depends(get_current_agent_device),
    agent_user: User = Depends(get_agent_user),
    project_service: ProjectService = Depends(get_project_service),
) -> ProjectStatusResponse:
    target_project_id = await project_service.resolve_agent_index_project_id(
        agent_user.id, body.project_id
    )
    project = await project_service.get_for_user(agent_user.id, target_project_id)
    if body.merkle_root:
        project.merkle_root = body.merkle_root
        await project_service._projects.session.flush()
    await mark_structural_upload_complete(
        project.id,
        body.index_generation,
        batch_seq=body.batch_seq,
    )
    project = await project_service.get_for_user(agent_user.id, target_project_id)
    if getattr(project, "is_overlay", False):
        await project_service.mark_overlay_row_status(project.id, status="ready")
    device.last_project_id = project.id
    return ProjectStatusResponse(
        project_id=project.id,
        index_status=project.index_status,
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
    )


@intelligence_router.get("/projects/{project_id}/symbols/resolve", response_model=SymbolResponse)
async def resolve_symbol(
    project_id: UUID,
    path: str,
    line: int,
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    current_user: User = Depends(get_current_user),
    project_service: ProjectService = Depends(get_project_service),
    query_service: QueryService = Depends(get_query_service),
) -> SymbolResponse:
    await project_service.get_for_user(current_user.id, project_id)
    overlay_id = await project_service.active_overlay_id(current_user.id, project_id)
    row = query_service.resolve_symbol(
        project_id, path, line, overlay_project_id=overlay_id
    )
    if row is None:
        from app.core.exceptions import NotFoundError

        raise NotFoundError("Symbol", f"{path}:{line}")
    return SymbolResponse(
        symbol_id=row["symbol_id"],
        qualified_name=row["qualified_name"],
        file_path=row["file_path"],
        kind=row["kind"],
        name=row["name"],
        start_line=row["start_line"],
        end_line=row["end_line"],
        signature=row.get("signature"),
        summary=row.get("summary"),
    )


@intelligence_router.get("/projects/{project_id}/symbols/{symbol_id}/context", response_model=SymbolContextResponse)
async def get_symbol_context(
    project_id: UUID,
    symbol_id: str,
    hops: int = 2,
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    current_user: User = Depends(get_current_user),
    project_service: ProjectService = Depends(get_project_service),
    query_service: QueryService = Depends(get_query_service),
) -> SymbolContextResponse:
    await project_service.get_for_user(current_user.id, project_id)
    overlay_id = await project_service.active_overlay_id(current_user.id, project_id)
    ctx = query_service.get_context(
        project_id, symbol_id, hops=hops, overlay_project_id=overlay_id
    )
    symbol = ctx.get("symbol")
    return SymbolContextResponse(
        symbol=_to_symbol(symbol) if symbol else None,
        callers=[_to_symbol(row) for row in ctx.get("callers", [])],
        callees=[_to_symbol(row) for row in ctx.get("callees", [])],
        unresolved_edges=ctx.get("unresolved_edges", []),
    )


@intelligence_router.get("/projects/{project_id}/insights", response_model=GraphInsightsResponse)
async def get_project_insights(
    project_id: UUID,
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    current_user: User = Depends(get_current_user),
    project_service: ProjectService = Depends(get_project_service),
    query_service: QueryService = Depends(get_query_service),
) -> GraphInsightsResponse:
    await project_service.get_for_user(current_user.id, project_id)
    raw = query_service.get_insights(project_id)
    return GraphInsightsResponse(**raw)


@intelligence_router.get(
    "/projects/{project_id}/language-capabilities",
    response_model=LanguageCapabilitiesResponse,
)
async def get_language_capabilities(
    project_id: UUID,
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    current_user: User = Depends(get_current_user),
    project_service: ProjectService = Depends(get_project_service),
    query_service: QueryService = Depends(get_query_service),
) -> LanguageCapabilitiesResponse:
    await project_service.get_for_user(current_user.id, project_id)
    raw = query_service.get_language_capabilities(project_id)
    return LanguageCapabilitiesResponse(project_id=project_id, **raw)


@intelligence_router.get("/projects/{project_id}/graph-diff", response_model=GraphDiffResponse)
async def get_graph_diff(
    project_id: UUID,
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    current_user: User = Depends(get_current_user),
    project_service: ProjectService = Depends(get_project_service),
    query_service: QueryService = Depends(get_query_service),
) -> GraphDiffResponse:
    await project_service.get_for_user(current_user.id, project_id)
    diff = query_service.get_graph_diff(project_id)
    if diff is None:
        return GraphDiffResponse()
    return GraphDiffResponse(**diff)


@intelligence_router.get("/projects/{project_id}/communities", response_model=list[CommunitySummary])
async def get_communities(
    project_id: UUID,
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    current_user: User = Depends(get_current_user),
    project_service: ProjectService = Depends(get_project_service),
    query_service: QueryService = Depends(get_query_service),
) -> list[CommunitySummary]:
    await project_service.get_for_user(current_user.id, project_id)
    return [CommunitySummary(**c) for c in query_service.get_communities(project_id)]


@intelligence_router.get("/projects/{project_id}/search", response_model=SearchResponse)
async def search_symbols(
    project_id: UUID,
    q: str,
    mode: str = "hybrid",
    limit: int = 20,
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    current_user: User = Depends(get_current_user),
    project_service: ProjectService = Depends(get_project_service),
    query_service: QueryService = Depends(get_query_service),
) -> SearchResponse:
    await project_service.get_for_user(current_user.id, project_id)
    overlay_id = await project_service.active_overlay_id(current_user.id, project_id)
    hits = await query_service.search(
        project_id, q, limit=limit, mode=mode, overlay_project_id=overlay_id
    )
    query_class = hits[0].get("query_class") if hits else None
    return SearchResponse(
        query=q,
        mode=mode,
        query_class=query_class,
        hits=[SearchHit(**hit) for hit in hits],
    )


@intelligence_router.get("/projects/{project_id}/context-pack")
async def get_context_pack(
    project_id: UUID,
    q: str,
    mode: str = "hybrid",
    limit: int = 20,
    token_budget: int = 6000,
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    current_user: User = Depends(get_current_user),
    project_service: ProjectService = Depends(get_project_service),
    query_service: QueryService = Depends(get_query_service),
) -> dict:
    await project_service.get_for_user(current_user.id, project_id)
    overlay_id = await project_service.active_overlay_id(current_user.id, project_id)
    hits = await query_service.search(
        project_id, q, limit=limit, mode=mode, overlay_project_id=overlay_id
    )
    return query_service.pack_context(project_id, q, hits, token_budget=token_budget)


@intelligence_router.get("/projects/{project_id}/integrity")
async def get_index_integrity(
    project_id: UUID,
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    current_user: User = Depends(get_current_user),
    project_service: ProjectService = Depends(get_project_service),
    query_service: QueryService = Depends(get_query_service),
) -> dict:
    await project_service.get_for_user(current_user.id, project_id)
    return query_service.reconcile_integrity(project_id)


@intelligence_router.get("/projects/{project_id}/repo-map", response_model=RepoMapResponse)
async def get_repo_map(
    project_id: UUID,
    q: str | None = None,
    limit_files: int = 20,
    limit_symbols: int = 40,
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    current_user: User = Depends(get_current_user),
    project_service: ProjectService = Depends(get_project_service),
    query_service: QueryService = Depends(get_query_service),
) -> RepoMapResponse:
    await project_service.get_for_user(current_user.id, project_id)
    raw = query_service.get_repo_map(
        project_id,
        query=q,
        limit_files=limit_files,
        limit_symbols=limit_symbols,
    )
    return RepoMapResponse(**raw)


def _to_symbol(row: dict) -> SymbolResponse:
    return SymbolResponse(
        symbol_id=row["symbol_id"],
        qualified_name=row["qualified_name"],
        file_path=row["file_path"],
        kind=row["kind"],
        name=row["name"],
        start_line=row["start_line"],
        end_line=row["end_line"],
        signature=row.get("signature"),
        summary=row.get("summary"),
    )


def _device_detail(device_service: AgentDeviceService, device: AgentDevice) -> AgentDeviceDetailResponse:
    return AgentDeviceDetailResponse(
        id=device.id,
        name=device.name,
        token_prefix=device.token_prefix,
        hostname=device.hostname,
        agent_version=device.agent_version,
        system_json=device.system_json,
        repos_json=device.repos_json,
        is_online=device_service.is_online(device),
        last_seen_at=device.last_seen_at,
        created_at=device.created_at,
    )
