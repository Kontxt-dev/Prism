from uuid import UUID

from app.core.enums import PreferencePresetId
from app.core.logging import get_logger
from app.engines.effective_preference import (
    build_effective_preference_state,
    build_scope_policy_from_effective,
    build_user_preferences_from_effective,
)
from app.repositories.preference_audit_repository import PreferenceAuditRepository
from app.repositories.project_preference_repository import ProjectPreferenceRepository
from app.repositories.project_repository import ProjectRepository
from app.schemas.user_preference import PolicyPreviewResponse, build_user_preference_response
from app.services.user_preference_service import UserPreferenceService

logger = get_logger(__name__)


class PreferencePolicyService:
    def __init__(
        self,
        preference_service: UserPreferenceService,
        project_repository: ProjectRepository,
        project_preference_repository: ProjectPreferenceRepository,
        audit_repository: PreferenceAuditRepository,
    ) -> None:
        self._preferences = preference_service
        self._projects = project_repository
        self._project_preferences = project_preference_repository
        self._audit = audit_repository

    async def get_policy_preview(
        self,
        user_id: UUID,
        *,
        project_id: UUID | None = None,
    ) -> PolicyPreviewResponse:
        preference = await self._preferences.get_or_create(user_id)
        project_preference = None

        if project_id is not None:
            project = await self._projects.get_by_id_for_user(project_id, user_id)
            if project is not None:
                project_preference = await self._project_preferences.get_by_project_id(project_id)

        state = build_effective_preference_state(
            preference,
            project_preference=project_preference,
            project_id=project_id,
        )

        return PolicyPreviewResponse(
            preferences=build_user_preferences_from_effective(state),
            scope_policy=build_scope_policy_from_effective(state),
            onboarding_completed=preference.onboarding_completed_at is not None,
            onboarding_skipped=preference.onboarding_skipped,
            active_preset=preference.active_preset,
            has_project_override=project_preference is not None,
        )

    async def list_audit_log(self, user_id: UUID, *, limit: int = 50):
        return await self._audit.list_for_user(user_id, limit=limit)

    async def list_presets(self):
        from app.core.preference_presets import list_preset_responses

        return list_preset_responses()

    async def apply_preset(self, user_id: UUID, preset_id: PreferencePresetId):
        preference = await self._preferences.apply_preset(user_id, preset_id)
        return build_user_preference_response(preference)
