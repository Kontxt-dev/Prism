"""Synthesis API — POST /registry/projects/{id}/synthesize.

Runs the full Prompt Synthesis Engine pipeline and returns a paste-ready
Cursor/Claude prompt with exact file:symbol:line change targets.

POST /registry/projects/{id}/synthesize
  → SynthesizeResponse (prompt + ChangePlan + confidence)
"""
import uuid
from uuid import UUID

from fastapi import APIRouter, Depends, status

from app.api.dependencies import (
    enforce_auth_write_rate_limit,
    get_current_user,
    get_project_repository,
)
from app.core.exceptions import NotFoundError
from app.core.logging import get_logger
from app.db.models.user import User
from app.db.session import get_db_session
from app.engines.effective_preference import (
    build_effective_preference_state,
    build_scope_policy_from_effective,
)
from app.repositories.project_preference_repository import ProjectPreferenceRepository
from app.repositories.project_repository import ProjectRepository
from app.repositories.user_preference_repository import UserPreferenceRepository
from app.schemas.synthesis import SynthesizeRequest, SynthesizeResponse
from app.synthesis.engine import synthesize

synthesis_router = APIRouter(prefix="/registry", tags=["synthesis"])
logger = get_logger(__name__)


async def _resolve_scope_policy(user_id: UUID, project_id: UUID) -> dict | None:
    try:
        async for session in get_db_session():
            pref = await UserPreferenceRepository(session).get_by_user_id(user_id)
            if pref is None:
                return None
            proj_pref = await ProjectPreferenceRepository(session).get_by_project_id(project_id)
            state = build_effective_preference_state(
                pref, project_preference=proj_pref, project_id=project_id
            )
            return build_scope_policy_from_effective(state).model_dump(mode="json")
    except Exception:
        return None
    return None


@synthesis_router.post(
    "/projects/{project_id}/synthesize",
    response_model=SynthesizeResponse,
    status_code=status.HTTP_200_OK,
    summary="Synthesize a paste-ready Cursor/Claude prompt for a task",
    description=(
        "Runs the full synthesis pipeline: retrieve candidates → pack context "
        "→ locate exact change targets (Gemini) → validate → compile. "
        "Returns a structured ChangePlan and a paste-ready prompt."
    ),
)
async def synthesize_prompt(
    project_id: UUID,
    body: SynthesizeRequest,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    project_repo: ProjectRepository = Depends(get_project_repository),
) -> SynthesizeResponse:
    """Synthesize a pinpoint Cursor/Claude prompt for the given task."""
    project = await project_repo.get_by_id_for_user(project_id, current_user.id)
    if project is None:
        raise NotFoundError("Project", str(project_id))

    task_id = uuid.uuid4()
    scope_policy = await _resolve_scope_policy(current_user.id, project_id)

    async for session in get_db_session():
        return await synthesize(
            task_id=task_id,
            project_id=project_id,
            request=body,
            session=session,
            scope_policy=scope_policy,
        )

    raise RuntimeError("Synthesis failed")
