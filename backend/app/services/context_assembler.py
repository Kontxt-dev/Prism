from uuid import UUID

from app.core.logging import bind_context, get_logger
from app.engines.preference_scope_builder import (
    build_scope_policy_from_preference,
    build_user_preferences_from_orm,
)
from app.schemas.context import RunContext, UserPreferences
from app.schemas.scope_policy import ScopePolicy
from app.services.user_preference_service import UserPreferenceService

logger = get_logger(__name__)


class ContextAssembler:
    def __init__(self, preference_service: UserPreferenceService) -> None:
        self._preferences = preference_service

    async def load_layer3_user_preferences(self, user_id: UUID) -> UserPreferences:
        preference = await self._preferences.get_or_create(user_id)
        layer3 = build_user_preferences_from_orm(preference)

        bind_context(user_id=str(user_id))
        logger.info(
            "context_assembler.layer3_loaded",
            user_id=str(user_id),
            default_mode=layer3.default_mode.value,
            output_style=layer3.output_style.value,
        )

        return layer3

    async def load_scope_policy(self, user_id: UUID) -> ScopePolicy:
        preference = await self._preferences.get_or_create(user_id)
        return build_scope_policy_from_preference(preference)

    async def bootstrap_run_context(
        self,
        *,
        user_id: UUID,
        run_id: UUID,
        session_id: UUID | None = None,
        project_id: UUID | None = None,
        original_input: str = "",
    ) -> RunContext:
        preference = await self._preferences.get_or_create(user_id)
        user_preferences = build_user_preferences_from_orm(preference)
        scope_policy = build_scope_policy_from_preference(preference)

        bind_context(user_id=str(user_id), run_id=str(run_id))
        logger.info(
            "context_assembler.run_context_bootstrapped",
            user_id=str(user_id),
            run_id=str(run_id),
            scope_mode=scope_policy.mode.value,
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
