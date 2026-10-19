from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request, Response, status

from app.api.dependencies import enforce_auth_read_rate_limit, enforce_auth_write_rate_limit, get_current_user, get_db
from app.api.intelligence_dependencies import get_project_repository
from app.config import settings
from app.core.access import load_project_for_user
from app.db.models.user import User
from app.repositories.oauth_connection_repository import OAuthConnectionRepository
from app.repositories.project_repository import ProjectRepository
from app.repositories.work_repository import (
    ContextRelationRepository,
    ProjectBindingRepository,
    SyncJobRepository,
    WorkEntityRepository,
)
from app.schemas.work import (
    ConfirmRelationRequest,
    ContextSnapshotResponse,
    CreateProjectBindingRequest,
    DevArtifactFeedbackRequest,
    IncidentConclusionRequest,
    ProjectBindingResponse,
    RejectRelationRequest,
    UpdateServiceMapRequest,
    WorkEntitySummary,
    WorkItemListResponse,
)
from app.work.adapters.elasticsearch.service import ElasticsearchService
from app.work.adapters.jira.service import JiraService
from app.work.adapters.jira.webhooks import JiraWebhookHandler
from app.work.adapters.notion.service import NotionService
from app.work.adapters.notion.webhooks import NotionWebhookHandler
from app.work.adapters.notion.normalizer import NotionNormalizer
from app.work.adapters.splunk.normalizer import DEFAULT_FIELD_MAP as SPLUNK_DEFAULT_FIELD_MAP
from app.work.adapters.splunk.service import SplunkService
from app.work.binding_service import BindingService
from app.work.adapters.elasticsearch.normalizer import DEFAULT_FIELD_MAP
from app.work.feedback import FeedbackFlywheel
from app.work.permissions import PermissionFilter
from app.core.logging import get_logger

logger = get_logger(__name__)
from app.work.recall.live_snapshot import JiraLiveSnapshotService
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter(prefix="/projects", tags=["work-context"])


def _binding_service(session: AsyncSession = Depends(get_db)) -> BindingService:
    from app.work.adapters.linear.service import LinearService

    oauth = OAuthConnectionRepository(session)
    return BindingService(
        session,
        binding_repo=ProjectBindingRepository(session),
        project_repo=ProjectRepository(session),
        jira_service=JiraService(oauth),
        notion_service=NotionService(oauth),
        linear_service=LinearService(oauth),
        elasticsearch_service=ElasticsearchService(oauth),
        splunk_service=SplunkService(oauth),
        sync_jobs=SyncJobRepository(session),
    )


@router.post(
    "/{project_id}/bindings",
    response_model=ProjectBindingResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_project_binding(
    project_id: UUID,
    body: CreateProjectBindingRequest,
    background_tasks: BackgroundTasks,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    binding_service: BindingService = Depends(_binding_service),
    session: AsyncSession = Depends(get_db),
) -> ProjectBindingResponse:
    external_meta: dict = {
        "site_url": body.site_url,
        "site_name": body.site_name,
        **(body.external_meta or {}),
    }
    if body.notion_work_databases:
        external_meta["notion_work_databases"] = body.notion_work_databases
    if body.provider == "elasticsearch":
        field_map = {**DEFAULT_FIELD_MAP, **(body.field_map or {})}
        # Do not default min_level to error — many apps log soft failures as WARNING
        # on a flat ``level`` field; forcing error-only hides the evidence chat needs.
        min_level = body.min_level or field_map.get("min_level")
        if min_level:
            field_map["min_level"] = min_level
        external_meta.update(
            {
                "field_map": field_map,
                "kibana_url": body.kibana_url or body.site_url,
            }
        )
        if min_level:
            external_meta["min_level"] = min_level
    elif body.provider == "splunk":
        field_map = {**SPLUNK_DEFAULT_FIELD_MAP, **(body.field_map or {})}
        external_meta.update(
            {
                "field_map": field_map,
                "sourcetype": body.sourcetype,
                "splunk_web_url": body.site_url,
            }
        )
    if body.service_map and body.provider in {"elasticsearch", "splunk"}:
        external_meta["service_map"] = body.service_map
    if body.provider in {"elasticsearch", "splunk"}:
        if body.default_service:
            external_meta["default_service"] = body.default_service
        elif body.service_map and len(body.service_map) == 1:
            external_meta["default_service"] = next(iter(body.service_map.keys()))
        if body.default_time_gte:
            external_meta["default_time_gte"] = body.default_time_gte
    elif body.provider == "grafana":
        resource_id = (body.external_resource_id or "").strip()
        # "alerts" / webhook bindings are not Prometheus datasource UIDs.
        non_ds = resource_id.lower() in {"", "alerts", "webhook", "none"}
        meta_in = body.external_meta or {}
        ds_uid = None if non_ds else resource_id
        if not ds_uid:
            raw_meta_uid = str(meta_in.get("datasource_uid") or "").strip()
            if raw_meta_uid and raw_meta_uid.lower() not in {"alerts", "webhook", "none"}:
                ds_uid = raw_meta_uid
        external_meta.update(
            {
                "datasource_uid": ds_uid,
                "datasource_type": meta_in.get("datasource_type"),
                "dashboard_uid": meta_in.get("dashboard_uid"),
                "dashboard_url": body.site_url or meta_in.get("dashboard_url"),
                "default_promql": meta_in.get("default_promql"),
                "site_url": body.site_url,
                "mode": meta_in.get("mode")
                or ("webhook" if non_ds else "api"),
            }
        )
    binding = await binding_service.create_binding(
        user_id=current_user.id,
        project_id=project_id,
        provider=body.provider,
        external_workspace_id=body.external_workspace_id,
        external_resource_id=body.external_resource_id,
        external_meta=external_meta,
    )
    await binding_service.enqueue_sync(binding.id, cold=True)
    await session.commit()
    return ProjectBindingResponse.model_validate(binding)


@router.get("/{project_id}/bindings", response_model=list[ProjectBindingResponse])
async def list_project_bindings(
    project_id: UUID,
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    current_user: User = Depends(get_current_user),
    binding_service: BindingService = Depends(_binding_service),
) -> list[ProjectBindingResponse]:
    bindings = await binding_service.list_bindings(project_id, current_user.id)
    return [ProjectBindingResponse.model_validate(b) for b in bindings]


@router.patch(
    "/{project_id}/bindings/{binding_id}/service-map",
    response_model=ProjectBindingResponse,
)
async def update_binding_service_map(
    project_id: UUID,
    binding_id: UUID,
    body: UpdateServiceMapRequest,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    binding_service: BindingService = Depends(_binding_service),
    session: AsyncSession = Depends(get_db),
) -> ProjectBindingResponse:
    binding = await binding_service.update_service_map(
        user_id=current_user.id,
        project_id=project_id,
        binding_id=binding_id,
        service_map=body.service_map,
    )
    await session.commit()
    return ProjectBindingResponse.model_validate(binding)


@router.post(
    "/{project_id}/incident-conclusions",
    status_code=status.HTTP_201_CREATED,
)
async def create_incident_conclusion(
    project_id: UUID,
    body: IncidentConclusionRequest,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    binding_service: BindingService = Depends(_binding_service),
    session: AsyncSession = Depends(get_db),
) -> dict:
    from app.core.exceptions import NotFoundError, ValidationError
    from app.work.observability.incident_memory import upsert_conclusion

    bindings = await binding_service.list_bindings(project_id, current_user.id)
    log_bindings = [
        b
        for b in bindings
        if b.provider in {"elasticsearch", "splunk"} and b.is_active
    ]
    binding = None
    if body.binding_id:
        binding = next((b for b in log_bindings if b.id == body.binding_id), None)
    elif log_bindings:
        binding = log_bindings[0]
    if binding is None:
        raise NotFoundError("ProjectBinding", "elasticsearch/splunk")
    saved = await upsert_conclusion(
        session,
        binding,
        title=body.title,
        body=body.body,
        service=body.service,
        error_signature=body.error_signature,
        root_cause=body.root_cause,
        ticket_key=body.ticket_key,
        pr_url=body.pr_url,
        confidence=body.confidence,
        ttl_days=body.ttl_days,
    )
    if saved is None:
        raise ValidationError("Failed to persist incident conclusion")
    await session.commit()
    return {
        "id": str(saved.id),
        "external_id": saved.external_id,
        "title": saved.title,
        "expires_at": (saved.metadata_json or {}).get("expires_at"),
    }


@router.post("/{project_id}/bindings/{binding_id}/sync", status_code=status.HTTP_202_ACCEPTED)
async def trigger_binding_sync(
    project_id: UUID,
    binding_id: UUID,
    cold: bool = Query(default=False),
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    binding_service: BindingService = Depends(_binding_service),
    session: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    bindings = await binding_service.list_bindings(project_id, current_user.id)
    if not any(b.id == binding_id for b in bindings):
        from app.core.exceptions import NotFoundError

        raise NotFoundError("ProjectBinding", str(binding_id))
    job_id = await binding_service.enqueue_sync(binding_id, cold=cold)
    await session.commit()
    return {"job_id": str(job_id), "status": "queued"}


_TICKET_ENTITY_TYPES = ("work_item", "epic")


@router.get("/{project_id}/work-items", response_model=WorkItemListResponse)
async def list_work_items(
    project_id: UUID,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    current_user: User = Depends(get_current_user),
    project_repo: ProjectRepository = Depends(get_project_repository),
    session: AsyncSession = Depends(get_db),
) -> WorkItemListResponse:
    await load_project_for_user(project_repo.session, current_user.id, project_id)
    entities = WorkEntityRepository(session)
    rows = await entities.list_for_project(
        project_id, entity_types=_TICKET_ENTITY_TYPES, limit=limit, offset=offset
    )
    rows = PermissionFilter().filter_entities(rows, user_id=str(current_user.id))
    total = await entities.count_for_project(project_id, entity_types=_TICKET_ENTITY_TYPES)
    return WorkItemListResponse(
        items=[
            WorkEntitySummary(
                id=row.id,
                external_id=row.external_id,
                title=row.title,
                status=row.status,
                entity_type=row.entity_type,
                external_url=row.external_url,
            )
            for row in rows
        ],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{project_id}/context/snapshot", response_model=ContextSnapshotResponse)
async def get_context_snapshot(
    project_id: UUID,
    work_key: str | None = Query(default=None),
    message: str | None = Query(default=None),
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    current_user: User = Depends(get_current_user),
    project_repo: ProjectRepository = Depends(get_project_repository),
    session: AsyncSession = Depends(get_db),
) -> ContextSnapshotResponse:
    await load_project_for_user(project_repo.session, current_user.id, project_id)
    recall = JiraLiveSnapshotService(session)
    snapshot = await recall.build_snapshot(
        project_id,
        user_id=str(current_user.id),
        work_key=work_key,
        message=message,
    )
    return ContextSnapshotResponse(**snapshot)


@router.post(
    "/{project_id}/context/relations/confirm",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
)
async def confirm_context_relation(
    project_id: UUID,
    body: ConfirmRelationRequest,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    project_repo: ProjectRepository = Depends(get_project_repository),
    session: AsyncSession = Depends(get_db),
) -> Response:
    await load_project_for_user(project_repo.session, current_user.id, project_id)
    relation_repo = ContextRelationRepository(session)
    relation = await relation_repo.get_by_id(body.relation_id)
    if relation is None or relation.project_id != project_id:
        from app.core.exceptions import NotFoundError

        raise NotFoundError("ContextRelation", str(body.relation_id))
    flywheel = FeedbackFlywheel(session)
    await flywheel.confirm_relation(body.relation_id)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{project_id}/context/relations/reject",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
)
async def reject_context_relation(
    project_id: UUID,
    body: RejectRelationRequest,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    project_repo: ProjectRepository = Depends(get_project_repository),
    session: AsyncSession = Depends(get_db),
) -> Response:
    await load_project_for_user(project_repo.session, current_user.id, project_id)
    relation_repo = ContextRelationRepository(session)
    relation = await relation_repo.get_by_id(body.relation_id)
    if relation is None or relation.project_id != project_id:
        from app.core.exceptions import NotFoundError

        raise NotFoundError("ContextRelation", str(body.relation_id))
    flywheel = FeedbackFlywheel(session)
    await flywheel.reject_relation(body.relation_id)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)

@router.post("/{project_id}/context/feedback/dev-artifact")
async def record_dev_artifact_feedback(
    project_id: UUID,
    body: DevArtifactFeedbackRequest,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    project_repo: ProjectRepository = Depends(get_project_repository),
    session: AsyncSession = Depends(get_db),
) -> dict[str, int]:
    await load_project_for_user(project_repo.session, current_user.id, project_id)
    flywheel = FeedbackFlywheel(session)
    saved = await flywheel.record_dev_artifact(
        project_id=project_id,
        issue_key=body.issue_key,
        changed_files=body.changed_files,
        artifact_type=body.artifact_type,
        artifact_id=body.artifact_id,
    )
    await session.commit()
    return {"relations_recorded": len(saved)}


webhooks_router = APIRouter(prefix="/webhooks", tags=["webhooks"])


@webhooks_router.post("/jira", status_code=status.HTTP_202_ACCEPTED)
async def jira_webhook(
    request: Request,
    binding_service: BindingService = Depends(_binding_service),
    session: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    raw = await request.body()
    signature = request.headers.get("X-Hub-Signature-256") or request.headers.get("X-Hub-Signature")
    authorization = request.headers.get("Authorization")
    handler = JiraWebhookHandler(session, binding_service)
    if not handler.verify_signature(raw, signature=signature, authorization=authorization):
        from app.core.exceptions import ForbiddenError

        raise ForbiddenError("Invalid Jira webhook signature")
    payload = await request.json()
    await handler.handle_event(payload)
    await session.commit()
    return {"status": "accepted"}


@webhooks_router.post("/notion", status_code=status.HTTP_202_ACCEPTED)
async def notion_webhook(
    request: Request,
    binding_service: BindingService = Depends(_binding_service),
    session: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    """Handle Notion webhook events for real-time page sync."""
    from app.core.exceptions import ForbiddenError
    from app.work.sync_orchestrator import SyncOrchestrator
    
    raw = await request.body()
    signature = request.headers.get("Notion-Signature")
    payload = await request.json()
    
    # Get binding for this webhook (Notion sends workspace_id in payload)
    workspace_id = payload.get("workspace_id")
    if not workspace_id:
        raise ForbiddenError("Missing workspace_id in Notion webhook")
    
    # Find binding by workspace_id in external_meta_json
    bindings_repo = ProjectBindingRepository(session)
    all_bindings = await bindings_repo.list_for_provider("notion")
    binding = None
    for b in all_bindings:
        meta = b.external_meta_json or {}
        if meta.get("workspace_id") == workspace_id:
            binding = b
            break
    
    if not binding:
        logger.warning("notion.webhook.no_binding", workspace_id=workspace_id)
        raise ForbiddenError(f"No binding found for workspace {workspace_id}")
    
    # Verify signature
    notion_service = NotionService(OAuthConnectionRepository(session))
    normalizer = NotionNormalizer()
    orchestrator = SyncOrchestrator(session)
    
    handler = NotionWebhookHandler(
        notion_service=notion_service,
        normalizer=normalizer,
        orchestrator=orchestrator,
    )
    
    if not handler.verify_signature(raw, signature):
        raise ForbiddenError("Invalid Notion webhook signature")
    
    # Handle event
    user_id = str(binding.user_id)  # User who set up the binding
    await handler.handle_event(payload, binding=binding, user_id=user_id)
    await session.commit()
    return {"status": "accepted"}


@webhooks_router.post("/github", status_code=status.HTTP_202_ACCEPTED)
async def github_webhook(
    request: Request,
    session: AsyncSession = Depends(get_db),
) -> dict:
    from app.core.exceptions import ForbiddenError
    from app.services.github_webhook import GitHubWebhookHandler

    raw = await request.body()
    signature = request.headers.get("X-Hub-Signature-256")
    handler = GitHubWebhookHandler(session)
    if not handler.verify_signature(raw, signature=signature):
        raise ForbiddenError("Invalid GitHub webhook signature")
    import json

    payload = json.loads(raw.decode("utf-8") or "{}")
    event = request.headers.get("X-GitHub-Event")
    result = await handler.handle_event(event, payload)
    await session.commit()
    return result


@webhooks_router.post("/linear", status_code=status.HTTP_202_ACCEPTED)
async def linear_webhook(
    request: Request,
    session: AsyncSession = Depends(get_db),
) -> dict:
    from app.core.exceptions import ForbiddenError
    from app.work.adapters.linear.webhooks import LinearWebhookHandler

    raw = await request.body()
    signature = request.headers.get("Linear-Signature")
    handler = LinearWebhookHandler(session)
    if settings.linear_webhook_secret and not handler.verify_signature(raw, signature):
        raise ForbiddenError("Invalid Linear webhook signature")
    import json

    payload = json.loads(raw.decode("utf-8") or "{}")
    result = await handler.handle(payload)
    await session.commit()
    return result


async def process_grafana_webhook_bg(
    payload: dict, project_id: UUID | None = None
) -> None:
    from app.db.session import async_session_factory
    from app.services.grafana_webhook import GrafanaWebhookHandler

    try:
        async with async_session_factory() as session:
            handler = GrafanaWebhookHandler(session)
            await handler.handle_event(payload, project_id=project_id)
            await session.commit()
    except Exception as exc:
        logger.exception("grafana.webhook.background_failed", error=str(exc))


@webhooks_router.post("/grafana", status_code=status.HTTP_202_ACCEPTED)
@webhooks_router.post(
    "/grafana/projects/{project_id}", status_code=status.HTTP_202_ACCEPTED
)
async def grafana_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_db),
    project_id: UUID | None = None,
) -> dict:
    from app.core.exceptions import ForbiddenError
    from app.services.grafana_webhook import GrafanaWebhookHandler

    auth_header = request.headers.get("Authorization")
    handler = GrafanaWebhookHandler(session)
    if not handler.verify_signature(auth_header):
        raise ForbiddenError("Invalid Grafana webhook authorization header")

    import json

    raw = await request.body()
    payload = json.loads(raw.decode("utf-8") or "{}")
    # Optional header override when using the shared URL.
    header_pid = request.headers.get("X-Prism-Project-Id")
    routed: UUID | None = project_id
    if routed is None and header_pid:
        try:
            routed = UUID(header_pid.strip())
        except ValueError:
            routed = None
    background_tasks.add_task(process_grafana_webhook_bg, payload, routed)
    return {"status": "accepted", "project_id": str(routed) if routed else None}


async def process_obs_alert_webhook_bg(
    provider: str, payload: dict, project_id: UUID | None
) -> None:
    from app.db.session import async_session_factory
    from app.services.obs_alert_webhook import ObsAlertWebhookHandler

    try:
        async with async_session_factory() as session:
            handler = ObsAlertWebhookHandler(session, provider=provider)
            await handler.handle_event(payload, project_id=project_id)
            await session.commit()
    except Exception as exc:
        logger.exception("obs.webhook.background_failed", provider=provider, error=str(exc))


@webhooks_router.post("/splunk", status_code=status.HTTP_202_ACCEPTED)
@webhooks_router.post(
    "/splunk/projects/{project_id}", status_code=status.HTTP_202_ACCEPTED
)
async def splunk_alert_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    project_id: UUID | None = None,
) -> dict:
    from app.core.exceptions import ForbiddenError
    from app.services.obs_alert_webhook import verify_obs_webhook_signature

    raw = await request.body()
    if not verify_obs_webhook_signature(
        "splunk", request.headers.get("Authorization"), raw_body=raw
    ):
        raise ForbiddenError("Invalid Splunk webhook authorization")
    import json

    payload = json.loads(raw.decode("utf-8") or "{}")
    background_tasks.add_task(process_obs_alert_webhook_bg, "splunk", payload, project_id)
    return {"status": "accepted"}


@webhooks_router.post("/kibana", status_code=status.HTTP_202_ACCEPTED)
@webhooks_router.post(
    "/kibana/projects/{project_id}", status_code=status.HTTP_202_ACCEPTED
)
async def kibana_alert_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    project_id: UUID | None = None,
) -> dict:
    from app.core.exceptions import ForbiddenError
    from app.services.obs_alert_webhook import verify_obs_webhook_signature

    raw = await request.body()
    if not verify_obs_webhook_signature(
        "elasticsearch", request.headers.get("Authorization"), raw_body=raw
    ):
        raise ForbiddenError("Invalid Kibana webhook authorization")
    import json

    payload = json.loads(raw.decode("utf-8") or "{}")
    background_tasks.add_task(
        process_obs_alert_webhook_bg, "elasticsearch", payload, project_id
    )
    return {"status": "accepted"}
