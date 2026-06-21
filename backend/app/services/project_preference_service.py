from uuid import UUID

from app.core.enums import PreferenceChangeSource
from app.core.exceptions import NotFoundError
from app.core.logging import bind_context, get_logger
from app.db.models.project_preference import ProjectPreference
from app.repositories.project_preference_repository import ProjectPreferenceRepository
from app.repositories.project_repository import ProjectRepository
from app.schemas.project_preference import ProjectPreferenceResponse, ProjectPreferenceUpdateRequest
from app.services.user_preference_service import UserPreferenceService

logger = get_logger(__name__)


class ProjectPreferenceService:
    def __init__(
        self,
        project_repository: ProjectRepository,
        project_preference_repository: ProjectPreferenceRepository,
        user_preference_service: UserPreferenceService,
    ) -> None:
        self._projects = project_repository
        self._project_preferences = project_preference_repository
        self._user_preferences = user_preference_service

    async def get_for_project(self, user_id: UUID, project_id: UUID) -> ProjectPreferenceResponse:
        await self._require_owned_project(user_id, project_id)
        preference = await self._project_preferences.get_by_project_id(project_id)
        return self._to_response(project_id, preference)

    async def upsert_for_project(
        self,
        user_id: UUID,
        project_id: UUID,
        body: ProjectPreferenceUpdateRequest,
    ) -> ProjectPreferenceResponse:
        await self._require_owned_project(user_id, project_id)
        updates = body.model_dump(exclude_unset=True)
        change_budget = updates.pop("change_budget", None)

        preference = ProjectPreference(project_id=project_id)
        for field, value in updates.items():
            setattr(preference, field, value.value if hasattr(value, "value") else value)
        if change_budget is not None:
            preference.change_budget_json = (
                change_budget.model_dump(mode="json")
                if hasattr(change_budget, "model_dump")
                else change_budget
            )

        saved = await self._project_preferences.upsert(preference)

        await self._user_preferences.record_audit(
            user_id,
            PreferenceChangeSource.PROJECT_OVERRIDE,
            updates | ({"change_budget": change_budget} if change_budget else {}),
            project_id=project_id,
        )

        bind_context(user_id=str(user_id), project_id=str(project_id))
        logger.info("project_preferences.updated", user_id=str(user_id), project_id=str(project_id))

        return self._to_response(project_id, saved)

    async def clear_for_project(self, user_id: UUID, project_id: UUID) -> None:
        await self._require_owned_project(user_id, project_id)
        await self._project_preferences.delete_for_project(project_id)
        await self._user_preferences.record_audit(
            user_id,
            PreferenceChangeSource.PROJECT_OVERRIDE,
            {"cleared": True},
            project_id=project_id,
        )

    async def _require_owned_project(self, user_id: UUID, project_id: UUID) -> None:
        project = await self._projects.get_by_id_for_user(project_id, user_id)
        if project is None:
            raise NotFoundError("Project", str(project_id))

    @staticmethod
    def _to_response(project_id: UUID, preference: ProjectPreference | None) -> ProjectPreferenceResponse:
        from app.core.enums import ApprovalMode, OutputStyle, ScopeMode
        from app.schemas.change_budget import ChangeBudget

        if preference is None:
            return ProjectPreferenceResponse(
                project_id=project_id,
                output_style=None,
                default_mode=None,
                default_approval_mode=None,
                change_budget=None,
                constraints=None,
            )

        change_budget = None
        if preference.change_budget_json is not None:
            change_budget = ChangeBudget.model_validate(preference.change_budget_json)

        return ProjectPreferenceResponse(
            project_id=project_id,
            output_style=OutputStyle(preference.output_style) if preference.output_style else None,
            default_mode=ScopeMode(preference.default_mode) if preference.default_mode else None,
            default_approval_mode=(
                ApprovalMode(preference.default_approval_mode) if preference.default_approval_mode else None
            ),
            change_budget=change_budget,
            constraints=preference.constraints,
        )
