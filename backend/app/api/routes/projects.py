from uuid import UUID

from fastapi import APIRouter, Depends, status

from app.api.dependencies import (
    enforce_auth_read_rate_limit,
    enforce_auth_write_rate_limit,
    get_current_user,
    get_project_preference_service,
)
from app.db.models.user import User
from app.schemas.project_preference import ProjectPreferenceResponse, ProjectPreferenceUpdateRequest
from app.services.project_preference_service import ProjectPreferenceService

projects_router = APIRouter(prefix="/projects", tags=["projects"])


@projects_router.get("/{project_id}/preferences", response_model=ProjectPreferenceResponse)
async def get_project_preferences(
    project_id: UUID,
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    current_user: User = Depends(get_current_user),
    project_preference_service: ProjectPreferenceService = Depends(get_project_preference_service),
) -> ProjectPreferenceResponse:
    return await project_preference_service.get_for_project(current_user.id, project_id)


@projects_router.patch("/{project_id}/preferences", response_model=ProjectPreferenceResponse)
async def update_project_preferences(
    project_id: UUID,
    body: ProjectPreferenceUpdateRequest,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    project_preference_service: ProjectPreferenceService = Depends(get_project_preference_service),
) -> ProjectPreferenceResponse:
    return await project_preference_service.upsert_for_project(current_user.id, project_id, body)


@projects_router.delete("/{project_id}/preferences", status_code=status.HTTP_204_NO_CONTENT)
async def clear_project_preferences(
    project_id: UUID,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    project_preference_service: ProjectPreferenceService = Depends(get_project_preference_service),
) -> None:
    await project_preference_service.clear_for_project(current_user.id, project_id)
