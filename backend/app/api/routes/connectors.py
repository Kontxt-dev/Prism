from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Body, Depends, Query, status
from fastapi.responses import RedirectResponse

from app.api.dependencies import (
    enforce_auth_read_rate_limit,
    enforce_auth_write_rate_limit,
    get_current_user,
    get_db,
    require_org_admin,
)
from app.api.intelligence_dependencies import (
    get_agent_device_service,
    get_connector_service,
    get_elasticsearch_service,
    get_github_service,
    get_grafana_service,
    get_jira_service,
    get_linear_service,
    get_notion_service,
    get_project_service,
    get_splunk_service,
)
from app.config import settings
from app.core.paths import normalize_agent_host_path
from app.db.models.user import User
from app.schemas.connectors import (
    ConnectorStatus,
    ElasticsearchConnectRequest,
    ElasticsearchConnectResponse,
    ElasticsearchIndexItem,
    ElasticsearchTestRequest,
    ElasticsearchTestResponse,
    GitHubAuthorizeResponse,
    GitHubConnectRequest,
    GitHubRepoItem,
    GrafanaConnectRequest,
    GrafanaConnectResponse,
    GrafanaDashboardItem,
    GrafanaDatasourceItem,
    GrafanaTestRequest,
    GrafanaTestResponse,
    LinkAgentRequest,
    SplunkConnectRequest,
    SplunkConnectResponse,
    SplunkIndexItem,
    SplunkTestRequest,
    SplunkTestResponse,
)
from app.schemas.work import (
    JiraAuthorizeResponse,
    JiraProjectItem,
    JiraSiteItem,
    NotionAuthorizeResponse,
    NotionDatabaseItem,
    NotionPageItem,
    NotionWorkspaceItem,
)
from app.schemas.intelligence import ProjectResponse
from app.services.agent_device_service import AgentDeviceService
from app.services.connector_service import ConnectorService
from app.services.github_service import GitHubService
from app.services.project_service import ProjectService
from app.tasks.github_tasks import schedule_github_index
from app.repositories.work_repository import ProjectBindingRepository
from app.work.adapters.elasticsearch.service import ElasticsearchService
from app.work.adapters.jira.service import JiraService
from app.work.adapters.notion.service import NotionService
from app.work.adapters.splunk.service import SplunkService
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter(prefix="/connectors", tags=["connectors"])


@router.get("", response_model=list[ConnectorStatus])
async def list_connectors(
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    current_user: User = Depends(get_current_user),
    connector_service: ConnectorService = Depends(get_connector_service),
) -> list[ConnectorStatus]:
    rows = await connector_service.list_connectors(current_user.id)
    return [ConnectorStatus(**row) for row in rows]


@router.get("/github/authorize", response_model=GitHubAuthorizeResponse)
async def github_authorize(
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    _admin=Depends(require_org_admin),
    current_user: User = Depends(get_current_user),
    github_service: GitHubService = Depends(get_github_service),
) -> GitHubAuthorizeResponse:
    url = await github_service.create_authorize_url(current_user.id)
    return GitHubAuthorizeResponse(authorize_url=url)


@router.get("/github/callback")
async def github_callback(
    code: str,
    state: str,
    github_service: GitHubService = Depends(get_github_service),
) -> RedirectResponse:
    user_id = await github_service.consume_oauth_state(state)
    await github_service.exchange_code(user_id=user_id, code=code, state=state)
    return RedirectResponse(url=f"{settings.frontend_url}/app/projects?github=connected")


@router.delete("/github", status_code=status.HTTP_204_NO_CONTENT)
async def github_disconnect(
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    _admin=Depends(require_org_admin),
    current_user: User = Depends(get_current_user),
    github_service: GitHubService = Depends(get_github_service),
) -> None:
    await github_service.disconnect(current_user.id)


@router.get("/github/repos", response_model=list[GitHubRepoItem])
async def github_list_repos(
    page: int = Query(default=1, ge=1),
    per_page: int = Query(default=50, ge=1, le=100),
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    _admin=Depends(require_org_admin),
    current_user: User = Depends(get_current_user),
    github_service: GitHubService = Depends(get_github_service),
) -> list[GitHubRepoItem]:
    repos = await github_service.list_repos(current_user.id, page=page, per_page=per_page)
    return [GitHubRepoItem(**repo) for repo in repos]


@router.post("/github/projects", response_model=ProjectResponse, status_code=status.HTTP_201_CREATED)
async def create_github_project(
    body: GitHubConnectRequest,
    background_tasks: BackgroundTasks,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    _admin=Depends(require_org_admin),
    current_user: User = Depends(get_current_user),
    connector_service: ConnectorService = Depends(get_connector_service),
    session: AsyncSession = Depends(get_db),
) -> ProjectResponse:
    project = await connector_service.create_github_project(
        user_id=current_user.id,
        repo_full_name=body.repo_full_name,
        branch=body.branch,
        name=body.name,
        device_id=body.device_id,
    )
    # BackgroundTasks can start before get_db's teardown commit; flush visibility first.
    await session.commit()
    background_tasks.add_task(
        schedule_github_index,
        project.id,
        current_user.id,
        body.repo_full_name,
        project.github_default_branch or "main",
    )
    return ProjectResponse.from_project(project)


@router.post("/projects/{project_id}/link-agent", response_model=ProjectResponse)
async def link_agent_to_project(
    project_id: UUID,
    body: LinkAgentRequest,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    connector_service: ConnectorService = Depends(get_connector_service),
    device_service: AgentDeviceService = Depends(get_agent_device_service),
    project_service: ProjectService = Depends(get_project_service),
) -> ProjectResponse:
    await device_service.get_for_user(current_user.id, body.device_id)
    project = await connector_service.link_agent_to_github_project(
        user_id=current_user.id,
        project_id=project_id,
        device_id=body.device_id,
        host_root_path=body.host_root_path,
    )
    await device_service.queue_index_command(
        device_id=body.device_id,
        project_id=project.id,
        root_path=normalize_agent_host_path(project.host_root_path or project.root_path),
    )
    return ProjectResponse.from_project(project)


@router.get("/jira/authorize", response_model=JiraAuthorizeResponse)
async def jira_authorize(
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    _admin=Depends(require_org_admin),
    current_user: User = Depends(get_current_user),
    jira_service: JiraService = Depends(get_jira_service),
) -> JiraAuthorizeResponse:
    url = await jira_service.create_authorize_url(current_user.id)
    return JiraAuthorizeResponse(authorize_url=url)


@router.get("/jira/callback")
async def jira_callback(
    code: str,
    state: str,
    jira_service: JiraService = Depends(get_jira_service),
    _db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    user_id = await jira_service.consume_oauth_state(state)
    await jira_service.exchange_code(user_id=user_id, code=code, state=state)
    return RedirectResponse(url=f"{settings.frontend_url}/app/connections/jira?connected=1")


@router.delete("/jira", status_code=status.HTTP_204_NO_CONTENT)
async def jira_disconnect(
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    _admin=Depends(require_org_admin),
    current_user: User = Depends(get_current_user),
    jira_service: JiraService = Depends(get_jira_service),
) -> None:
    await jira_service.disconnect(current_user.id)


@router.get("/jira/sites", response_model=list[JiraSiteItem])
async def jira_list_sites(
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    _admin=Depends(require_org_admin),
    current_user: User = Depends(get_current_user),
    jira_service: JiraService = Depends(get_jira_service),
) -> list[JiraSiteItem]:
    sites = await jira_service.list_sites(current_user.id)
    return [JiraSiteItem(**site) for site in sites]


@router.get("/jira/projects", response_model=list[JiraProjectItem])
async def jira_list_projects(
    cloud_id: str = Query(..., min_length=1),
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    _admin=Depends(require_org_admin),
    current_user: User = Depends(get_current_user),
    jira_service: JiraService = Depends(get_jira_service),
) -> list[JiraProjectItem]:
    projects = await jira_service.list_projects(current_user.id, cloud_id)
    return [JiraProjectItem(**project) for project in projects]


@router.get("/notion/authorize", response_model=NotionAuthorizeResponse)
async def notion_authorize(
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    _admin=Depends(require_org_admin),
    current_user: User = Depends(get_current_user),
    notion_service: NotionService = Depends(get_notion_service),
) -> NotionAuthorizeResponse:
    url = await notion_service.create_authorize_url(current_user.id)
    return NotionAuthorizeResponse(authorize_url=url)


@router.get("/notion/callback")
async def notion_callback(
    code: str,
    state: str,
    notion_service: NotionService = Depends(get_notion_service),
    _db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    user_id = await notion_service.consume_oauth_state(state)
    await notion_service.exchange_code(user_id=user_id, code=code, state=state)
    return RedirectResponse(url=f"{settings.frontend_url}/app/connections/notion?connected=1")


@router.delete("/notion", status_code=status.HTTP_204_NO_CONTENT)
async def notion_disconnect(
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    _admin=Depends(require_org_admin),
    current_user: User = Depends(get_current_user),
    notion_service: NotionService = Depends(get_notion_service),
) -> None:
    await notion_service.disconnect(current_user.id)


@router.get("/notion/workspaces", response_model=list[NotionWorkspaceItem])
async def notion_list_workspaces(
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    _admin=Depends(require_org_admin),
    current_user: User = Depends(get_current_user),
    notion_service: NotionService = Depends(get_notion_service),
) -> list[NotionWorkspaceItem]:
    workspaces = await notion_service.list_workspaces(current_user.id)
    return [NotionWorkspaceItem(**ws) for ws in workspaces]


@router.get("/notion/pages", response_model=list[NotionPageItem])
async def notion_list_pages(
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    _admin=Depends(require_org_admin),
    current_user: User = Depends(get_current_user),
    notion_service: NotionService = Depends(get_notion_service),
) -> list[NotionPageItem]:
    pages = await notion_service.list_pages(current_user.id)
    return [NotionPageItem(**page) for page in pages]


@router.get("/notion/databases", response_model=list[NotionDatabaseItem])
async def notion_list_databases(
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    _admin=Depends(require_org_admin),
    current_user: User = Depends(get_current_user),
    notion_service: NotionService = Depends(get_notion_service),
) -> list[NotionDatabaseItem]:
    databases = await notion_service.list_databases(current_user.id)
    return [NotionDatabaseItem(**row) for row in databases]


@router.get("/linear/authorize")
async def linear_authorize(
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    _admin=Depends(require_org_admin),
    current_user: User = Depends(get_current_user),
    linear_service=Depends(get_linear_service),
) -> dict:
    url = await linear_service.create_authorize_url(current_user.id)
    return {"authorize_url": url}


@router.get("/linear/callback")
async def linear_callback(
    code: str,
    state: str,
    linear_service=Depends(get_linear_service),
) -> RedirectResponse:
    user_id = await linear_service.consume_oauth_state(state)
    await linear_service.exchange_code(user_id=user_id, code=code, state=state)
    return RedirectResponse(url=f"{settings.frontend_url}/app/connections?linear=connected")


@router.delete("/linear", status_code=status.HTTP_204_NO_CONTENT)
async def linear_disconnect(
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    _admin=Depends(require_org_admin),
    current_user: User = Depends(get_current_user),
    linear_service=Depends(get_linear_service),
) -> None:
    await linear_service.disconnect(current_user.id)


@router.get("/linear/teams")
async def linear_list_teams(
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    _admin=Depends(require_org_admin),
    current_user: User = Depends(get_current_user),
    linear_service=Depends(get_linear_service),
) -> list[dict]:
    return await linear_service.list_teams(current_user.id)


@router.post("/elasticsearch/test", response_model=ElasticsearchTestResponse)
async def elasticsearch_test(
    body: ElasticsearchTestRequest,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    _admin=Depends(require_org_admin),
    current_user: User = Depends(get_current_user),
    elasticsearch_service: ElasticsearchService = Depends(get_elasticsearch_service),
) -> ElasticsearchTestResponse:
    _ = current_user
    info = await elasticsearch_service.ping(
        url=body.url, api_key=body.api_key, verify_tls=body.verify_tls
    )
    return ElasticsearchTestResponse(
        ok=True,
        cluster_name=info.get("cluster_name"),
        version=info.get("version"),
    )


@router.post(
    "/elasticsearch",
    response_model=ElasticsearchConnectResponse,
    status_code=status.HTTP_201_CREATED,
)
async def elasticsearch_connect(
    body: ElasticsearchConnectRequest,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    _admin=Depends(require_org_admin),
    current_user: User = Depends(get_current_user),
    elasticsearch_service: ElasticsearchService = Depends(get_elasticsearch_service),
    session: AsyncSession = Depends(get_db),
) -> ElasticsearchConnectResponse:
    conn = await elasticsearch_service.connect(
        user_id=current_user.id,
        url=body.url,
        api_key=body.api_key,
        verify_tls=body.verify_tls,
    )
    await session.commit()
    return ElasticsearchConnectResponse(
        connected=True,
        login=conn.external_login,
        cluster_identity=conn.provider_account_id,
    )


@router.get("/elasticsearch/indices", response_model=list[ElasticsearchIndexItem])
async def elasticsearch_list_indices(
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    _admin=Depends(require_org_admin),
    current_user: User = Depends(get_current_user),
    elasticsearch_service: ElasticsearchService = Depends(get_elasticsearch_service),
) -> list[ElasticsearchIndexItem]:
    rows = await elasticsearch_service.list_indices(current_user.id)
    return [ElasticsearchIndexItem(**row) for row in rows]


@router.delete("/elasticsearch", status_code=status.HTTP_204_NO_CONTENT)
async def elasticsearch_disconnect(
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    _admin=Depends(require_org_admin),
    current_user: User = Depends(get_current_user),
    elasticsearch_service: ElasticsearchService = Depends(get_elasticsearch_service),
    session: AsyncSession = Depends(get_db),
) -> None:
    await elasticsearch_service.disconnect(current_user.id)
    await ProjectBindingRepository(session).deactivate_for_user_provider(
        current_user.id, "elasticsearch"
    )
    await session.commit()


@router.post("/splunk/test", response_model=SplunkTestResponse)
async def splunk_test(
    body: SplunkTestRequest,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    _admin=Depends(require_org_admin),
    current_user: User = Depends(get_current_user),
    splunk_service: SplunkService = Depends(get_splunk_service),
) -> SplunkTestResponse:
    _ = current_user
    info = await splunk_service.ping(
        url=body.url, token=body.token, verify_tls=body.verify_tls
    )
    return SplunkTestResponse(
        ok=True,
        server_name=info.get("server_name"),
        version=info.get("version"),
    )


@router.post(
    "/splunk",
    response_model=SplunkConnectResponse,
    status_code=status.HTTP_201_CREATED,
)
async def splunk_connect(
    body: SplunkConnectRequest,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    _admin=Depends(require_org_admin),
    current_user: User = Depends(get_current_user),
    splunk_service: SplunkService = Depends(get_splunk_service),
    session: AsyncSession = Depends(get_db),
) -> SplunkConnectResponse:
    conn = await splunk_service.connect(
        user_id=current_user.id,
        url=body.url,
        token=body.token,
        verify_tls=body.verify_tls,
    )
    await session.commit()
    return SplunkConnectResponse(
        connected=True,
        login=conn.external_login,
        instance_identity=conn.provider_account_id,
    )


@router.get("/splunk/indexes", response_model=list[SplunkIndexItem])
async def splunk_list_indexes(
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    _admin=Depends(require_org_admin),
    current_user: User = Depends(get_current_user),
    splunk_service: SplunkService = Depends(get_splunk_service),
) -> list[SplunkIndexItem]:
    rows = await splunk_service.list_indexes(current_user.id)
    return [SplunkIndexItem(**row) for row in rows]


@router.delete("/splunk", status_code=status.HTTP_204_NO_CONTENT)
async def splunk_disconnect(
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    _admin=Depends(require_org_admin),
    current_user: User = Depends(get_current_user),
    splunk_service: SplunkService = Depends(get_splunk_service),
    session: AsyncSession = Depends(get_db),
) -> None:
    await splunk_service.disconnect(current_user.id)
    await ProjectBindingRepository(session).deactivate_for_user_provider(
        current_user.id, "splunk"
    )
    await session.commit()


@router.post("/grafana/test", response_model=GrafanaTestResponse)
async def grafana_test(
    body: GrafanaTestRequest,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    _admin=Depends(require_org_admin),
    current_user: User = Depends(get_current_user),
    grafana_service=Depends(get_grafana_service),
) -> GrafanaTestResponse:
    _ = current_user
    info = await grafana_service.ping(
        url=body.url, api_token=body.api_token, verify_tls=body.verify_tls
    )
    return GrafanaTestResponse(
        ok=True,
        org_name=info.get("org_name"),
        version=info.get("version"),
    )


@router.post(
    "/grafana",
    response_model=GrafanaConnectResponse,
    status_code=status.HTTP_201_CREATED,
)
async def grafana_connect(
    body: GrafanaConnectRequest | None = Body(default=None),
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    _admin=Depends(require_org_admin),
    current_user: User = Depends(get_current_user),
    grafana_service=Depends(get_grafana_service),
    session: AsyncSession = Depends(get_db),
) -> GrafanaConnectResponse:
    payload = body or GrafanaConnectRequest(webhook_only=True)
    conn = await grafana_service.connect(
        current_user.id,
        url=payload.url,
        api_token=payload.api_token,
        verify_tls=payload.verify_tls,
        webhook_only=payload.webhook_only or not (payload.url and payload.api_token),
    )
    await session.commit()
    st = await grafana_service.status(current_user.id)
    return GrafanaConnectResponse(
        connected=True,
        login=conn.external_login or st.get("login"),
        instance_identity=conn.provider_account_id,
        mode=st.get("mode"),
    )


@router.get("/grafana/datasources", response_model=list[GrafanaDatasourceItem])
async def grafana_list_datasources(
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    _admin=Depends(require_org_admin),
    current_user: User = Depends(get_current_user),
    grafana_service=Depends(get_grafana_service),
) -> list[GrafanaDatasourceItem]:
    rows = await grafana_service.list_datasources(current_user.id)
    return [GrafanaDatasourceItem(**row) for row in rows]


@router.get("/grafana/dashboards", response_model=list[GrafanaDashboardItem])
async def grafana_list_dashboards(
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    _admin=Depends(require_org_admin),
    current_user: User = Depends(get_current_user),
    grafana_service=Depends(get_grafana_service),
) -> list[GrafanaDashboardItem]:
    rows = await grafana_service.list_dashboards(current_user.id)
    return [GrafanaDashboardItem(**row) for row in rows]


@router.delete("/grafana", status_code=status.HTTP_204_NO_CONTENT)
async def grafana_disconnect(
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    _admin=Depends(require_org_admin),
    current_user: User = Depends(get_current_user),
    grafana_service=Depends(get_grafana_service),
    session: AsyncSession = Depends(get_db),
) -> None:
    await grafana_service.disconnect(current_user.id)
    await ProjectBindingRepository(session).deactivate_for_user_provider(
        current_user.id, "grafana"
    )
    await session.commit()
