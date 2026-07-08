"""F17 — Project Registry API.

Endpoints:
  POST   /registry/projects            — connect (register) a project
  GET    /registry/projects            — list user's projects
  GET    /registry/projects/{id}       — get project detail
  DELETE /registry/projects/{id}       — remove project
  POST   /registry/projects/{id}/reindex — trigger reindex
  GET    /registry/projects/{id}/files — list indexed files
  POST   /registry/projects/{id}/relevant-files — find relevant files for a task
"""
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, status

from app.api.dependencies import (
    enforce_auth_read_rate_limit,
    enforce_auth_write_rate_limit,
    get_current_user,
    get_project_repository,
)
from app.core.enums import IndexStatus, ProjectSource
from app.core.exceptions import ConflictError, NotFoundError
from app.core.logging import get_logger
from app.db.models.user import User
from app.indexer.retriever import ScoredFile, find_relevant_files
from app.indexer.service import get_indexer
from app.repositories.project_repository import ProjectFileRepository, ProjectRepository
from app.schemas.project import (
    ProjectConnectRequest,
    ProjectFileResponse,
    ProjectListResponse,
    ProjectResponse,
    ReindexResponse,
    RelevantFilesRequest,
)
from app.db.session import get_db_session

registry_router = APIRouter(prefix="/registry", tags=["registry"])
logger = get_logger(__name__)


# ── Project CRUD ─────────────────────────────────────────────────────────────

@registry_router.post(
    "/projects",
    response_model=ProjectResponse,
    status_code=status.HTTP_201_CREATED,
)
async def connect_project(
    body: ProjectConnectRequest,
    background_tasks: BackgroundTasks,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    project_repo: ProjectRepository = Depends(get_project_repository),
) -> ProjectResponse:
    """Register a new project and trigger a fast background scan."""
    existing = await project_repo.get_by_path_for_user(current_user.id, body.root_path)
    if existing:
        raise ConflictError(f"Project at '{body.root_path}' is already connected")

    project = await project_repo.create(
        user_id=current_user.id,
        name=body.name,
        root_path=body.root_path,
        source=ProjectSource.MANUAL,
    )

    indexer = get_indexer()
    background_tasks.add_task(indexer.enqueue_fast_scan, project.id, project.root_path)

    logger.info("registry.project_connected", project_id=str(project.id), user_id=str(current_user.id))
    return ProjectResponse.model_validate(project)


@registry_router.get("/projects", response_model=ProjectListResponse)
async def list_projects(
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    current_user: User = Depends(get_current_user),
    project_repo: ProjectRepository = Depends(get_project_repository),
) -> ProjectListResponse:
    projects = await project_repo.list_for_user(current_user.id, limit=100)
    return ProjectListResponse(
        projects=[ProjectResponse.model_validate(p) for p in projects],
        count=len(projects),
    )


@registry_router.get("/projects/{project_id}", response_model=ProjectResponse)
async def get_project(
    project_id: UUID,
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    current_user: User = Depends(get_current_user),
    project_repo: ProjectRepository = Depends(get_project_repository),
) -> ProjectResponse:
    project = await project_repo.get_by_id_for_user(project_id, current_user.id)
    if project is None:
        raise NotFoundError("Project", str(project_id))
    return ProjectResponse.model_validate(project)


@registry_router.delete("/projects/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_project(
    project_id: UUID,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    project_repo: ProjectRepository = Depends(get_project_repository),
) -> None:
    project = await project_repo.get_by_id_for_user(project_id, current_user.id)
    if project is None:
        raise NotFoundError("Project", str(project_id))
    await project_repo.delete(project)
    logger.info("registry.project_removed", project_id=str(project_id), user_id=str(current_user.id))


# ── Reindex ──────────────────────────────────────────────────────────────────

@registry_router.post("/projects/{project_id}/reindex", response_model=ReindexResponse)
async def reindex_project(
    project_id: UUID,
    background_tasks: BackgroundTasks,
    deep: bool = False,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    project_repo: ProjectRepository = Depends(get_project_repository),
) -> ReindexResponse:
    """Trigger a fast (or deep) background scan."""
    project = await project_repo.get_by_id_for_user(project_id, current_user.id)
    if project is None:
        raise NotFoundError("Project", str(project_id))

    indexer = get_indexer()
    host_root = project.host_root_path or project.root_path
    if deep:
        background_tasks.add_task(
            indexer.enqueue_deep_scan, project.id, project.root_path, host_root
        )
        msg = "Deep scan enqueued"
    else:
        background_tasks.add_task(
            indexer.enqueue_fast_scan, project.id, project.root_path, host_root
        )
        msg = "Fast scan enqueued"

    # Reset status immediately so the UI shows "indexing"
    project.index_status = IndexStatus.INDEXING_FAST
    logger.info("registry.reindex_enqueued", project_id=str(project_id), deep=deep)

    return ReindexResponse(
        project_id=project.id,
        index_status=IndexStatus.INDEXING_FAST,
        message=msg,
    )


# ── Indexed files ─────────────────────────────────────────────────────────────

@registry_router.get("/projects/{project_id}/files", response_model=list[ProjectFileResponse])
async def list_project_files(
    project_id: UUID,
    limit: int = 100,
    offset: int = 0,
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    current_user: User = Depends(get_current_user),
    project_repo: ProjectRepository = Depends(get_project_repository),
) -> list[ProjectFileResponse]:
    project = await project_repo.get_by_id_for_user(project_id, current_user.id)
    if project is None:
        raise NotFoundError("Project", str(project_id))

    async for session in get_db_session():
        file_repo = ProjectFileRepository(session)
        files = await file_repo.list_for_project(project_id, limit=limit, offset=offset)
        return [ProjectFileResponse.model_validate(f) for f in files]

    return []


# ── Relevant files (F19) ──────────────────────────────────────────────────────

@registry_router.post(
    "/projects/{project_id}/relevant-files",
    response_model=list[dict],
)
async def relevant_files(
    project_id: UUID,
    body: RelevantFilesRequest,
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    current_user: User = Depends(get_current_user),
    project_repo: ProjectRepository = Depends(get_project_repository),
) -> list[dict]:
    """F19 — return files most relevant to the given task description."""
    project = await project_repo.get_by_id_for_user(project_id, current_user.id)
    if project is None:
        raise NotFoundError("Project", str(project_id))

    async for session in get_db_session():
        scored = await find_relevant_files(project_id, body.task, session, limit=body.limit)
        return [
            {
                "path": f.path,
                "language": f.language,
                "summary": f.summary,
                "score": round(f.score, 3),
            }
            for f in scored
        ]

    return []
