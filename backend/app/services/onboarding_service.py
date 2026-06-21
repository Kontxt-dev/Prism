from uuid import UUID

from app.core.enums import PreferenceChangeSource
from app.core.logging import bind_context, get_logger
from app.engines.onboarding_mapper import OnboardingPreferenceMapping, map_onboarding_answers
from app.schemas.onboarding import OnboardingAnswersRequest, OnboardingApplyResponse
from app.schemas.user_preference import build_user_preference_response
from app.services.user_preference_service import UserPreferenceService

logger = get_logger(__name__)


class OnboardingService:
    def __init__(self, preference_service: UserPreferenceService) -> None:
        self._preferences = preference_service

    def map_answers(self, answers: OnboardingAnswersRequest) -> OnboardingPreferenceMapping:
        return map_onboarding_answers(answers)

    async def apply_answers(
        self,
        user_id: UUID,
        answers: OnboardingAnswersRequest,
    ) -> OnboardingApplyResponse:
        mapping = self.map_answers(answers)
        preference = await self._preferences.update(
            user_id,
            mapping.preferences,
            source=PreferenceChangeSource.ONBOARDING,
        )
        preference = await self._preferences.mark_onboarding_complete(user_id, skipped=False)

        bind_context(user_id=str(user_id))
        logger.info(
            "onboarding.applied",
            user_id=str(user_id),
            task_type=answers.task_type.value,
            existing_code=answers.existing_code.value,
            carefulness=answers.carefulness.value,
            project_connection=answers.project_connection.value,
            scope_mode=mapping.scope_policy.mode.value,
        )

        return OnboardingApplyResponse(
            preferences=build_user_preference_response(preference),
            scope_policy=mapping.scope_policy,
        )

    async def skip_onboarding(self, user_id: UUID) -> None:
        await self._preferences.mark_onboarding_complete(user_id, skipped=True)
        bind_context(user_id=str(user_id))
        logger.info("onboarding.skipped", user_id=str(user_id))
