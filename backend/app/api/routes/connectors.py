from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, Query, status
from fastapi.responses import RedirectResponse

from app.api.dependencies import enforce_auth_read_rate_limit, enforce_auth_write_rate_limit, get_current_user
from app.api.intelligence_dependencies import (
    get_agent_device_service,
    get_connector_service,
    get_github_service,
    get_project_repository,
    get_project_service,
)
from app.repositories.project_repository import ProjectRepository
from app.config import settings
from app.db.models.user import User
from app.schemas.connectors import (
    ConnectorStatus,
    GitHubAuthorizeResponse,
    GitHubConnectRequest,
    GitHubRepoItem,
    LinkAgentRequest,
)
from app.schemas.intelligence import ProjectResponse
from app.services.agent_device_service import AgentDeviceService
from app.services.connector_service import ConnectorService
from app.services.github_service import GitHubService
from app.services.project_service import ProjectService
from app.tasks.github_tasks import run_github_index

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
    return RedirectResponse(url=f"{settings.frontend_url}/app/connections/github?connected=1")


@router.delete("/github", status_code=status.HTTP_204_NO_CONTENT)
async def github_disconnect(
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    github_service: GitHubService = Depends(get_github_service),
) -> None:
    await github_service.disconnect(current_user.id)


@router.get("/github/repos", response_model=list[GitHubRepoItem])
async def github_list_repos(
    page: int = Query(default=1, ge=1),
    per_page: int = Query(default=50, ge=1, le=100),
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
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
    current_user: User = Depends(get_current_user),
    connector_service: ConnectorService = Depends(get_connector_service),
    project_repository: ProjectRepository = Depends(get_project_repository),
) -> ProjectResponse:
    project = await connector_service.create_github_project(
        user_id=current_user.id,
        repo_full_name=body.repo_full_name,
        branch=body.branch,
        name=body.name,
        device_id=body.device_id,
    )
    await project_repository.session.commit()
    background_tasks.add_task(
        run_github_index,
        project.id,
        current_user.id,
        body.repo_full_name,
        project.github_default_branch or "main",
    )
    return ProjectResponse.model_validate(project)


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
        root_path=project.host_root_path or project.root_path,
    )
    return ProjectResponse.model_validate(project)
