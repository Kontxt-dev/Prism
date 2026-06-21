from uuid import UUID

from app.core.logging import bind_context, get_logger
from app.engines.effective_preference import (
    build_effective_preference_state,
    build_preference_snapshot,
    build_scope_policy_from_effective,
    build_user_preferences_from_effective,
)
from app.repositories.project_preference_repository import ProjectPreferenceRepository
from app.repositories.project_repository import ProjectRepository
from app.repositories.prompt_run_repository import PromptRunRepository
from app.schemas.context import RunContext, UserPreferences
from app.schemas.scope_policy import ScopePolicy
from app.services.user_preference_service import UserPreferenceService

logger = get_logger(__name__)


class ContextAssembler:
    def __init__(
        self,
        preference_service: UserPreferenceService,
        project_repository: ProjectRepository,
        project_preference_repository: ProjectPreferenceRepository,
        prompt_run_repository: PromptRunRepository,
    ) -> None:
        self._preferences = preference_service
        self._projects = project_repository
        self._project_preferences = project_preference_repository
        self._runs = prompt_run_repository

    async def _resolve_project_preference(self, user_id: UUID, project_id: UUID | None):
        if project_id is None:
            return None
        project = await self._projects.get_by_id_for_user(project_id, user_id)
        if project is None:
            return None
        return await self._project_preferences.get_by_project_id(project_id)

    async def load_layer3_user_preferences(
        self,
        user_id: UUID,
        *,
        project_id: UUID | None = None,
    ) -> UserPreferences:
        preference = await self._preferences.get_or_create(user_id)
        project_preference = await self._resolve_project_preference(user_id, project_id)
        state = build_effective_preference_state(
            preference,
            project_preference=project_preference,
            project_id=project_id,
        )
        layer3 = build_user_preferences_from_effective(state)

        bind_context(user_id=str(user_id))
        logger.info(
            "context_assembler.layer3_loaded",
            user_id=str(user_id),
            default_mode=layer3.default_mode.value,
            output_style=layer3.output_style.value,
            project_id=str(project_id) if project_id else None,
        )

        return layer3

    async def load_scope_policy(self, user_id: UUID, *, project_id: UUID | None = None) -> ScopePolicy:
        preference = await self._preferences.get_or_create(user_id)
        project_preference = await self._resolve_project_preference(user_id, project_id)
        state = build_effective_preference_state(
            preference,
            project_preference=project_preference,
            project_id=project_id,
        )
        return build_scope_policy_from_effective(state)

    async def bootstrap_run_context(
        self,
        *,
        user_id: UUID,
        run_id: UUID,
        session_id: UUID | None = None,
        project_id: UUID | None = None,
        original_input: str = "",
        persist_snapshot: bool = True,
    ) -> RunContext:
        preference = await self._preferences.get_or_create(user_id)
        project_preference = await self._resolve_project_preference(user_id, project_id)
        state = build_effective_preference_state(
            preference,
            project_preference=project_preference,
            project_id=project_id,
        )
        user_preferences = build_user_preferences_from_effective(state)
        scope_policy = build_scope_policy_from_effective(state)

        if persist_snapshot:
            snapshot = build_preference_snapshot(state)
            await self._runs.attach_preference_snapshot(run_id, user_id, snapshot)
            scope_policy_json = scope_policy.model_dump(mode="json")
            run = await self._runs.get_by_id_for_user(run_id, user_id)
            if run is not None:
                run.scope_policy_json = scope_policy_json
                await self._runs.session.flush()

        bind_context(user_id=str(user_id), run_id=str(run_id))
        logger.info(
            "context_assembler.run_context_bootstrapped",
            user_id=str(user_id),
            run_id=str(run_id),
            scope_mode=scope_policy.mode.value,
            project_id=str(project_id) if project_id else None,
        )

        return RunContext(
            run_id=run_id,
            session_id=session_id,
            user_id=user_id,
            project_id=project_id,
            original_input=original_input,
            user_preferences=user_preferences,
            scope_policy=scope_policy,
        )
