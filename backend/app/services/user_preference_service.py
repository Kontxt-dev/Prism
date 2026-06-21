from uuid import UUID

from app.core.enums import ApprovalMode, ExpertiseLevel, OutputStyle, RefactorLevel, ScopeMode
from app.core.logging import bind_context, get_logger
from app.db.models.user import UserPreference
from app.repositories.user_preference_repository import UserPreferenceRepository
from app.schemas.user_preference import ChangeBudget, UserPreferenceUpdateRequest

logger = get_logger(__name__)

DEFAULT_CHANGE_BUDGET = ChangeBudget(
    max_files_to_edit=3,
    max_new_files=0,
    refactor_level=RefactorLevel.NONE,
    must_follow_existing=True,
    architecture_changes=False,
)


class UserPreferenceService:
    def __init__(self, preference_repository: UserPreferenceRepository) -> None:
        self._preferences = preference_repository

    async def ensure_default_policy(self, user_id: UUID) -> UserPreference:
        """Create conservative onboarding defaults on register or first login."""
        return await self.get_or_create(user_id)

    async def get_or_create(self, user_id: UUID) -> UserPreference:
        existing = await self._preferences.get_by_user_id(user_id)
        if existing is not None:
            return existing

        preference = UserPreference(
            user_id=user_id,
            output_style=OutputStyle.BALANCED,
            expertise_level=ExpertiseLevel.INTERMEDIATE,
            preferred_model=None,
            domain_tags=[],
            constraints=None,
            default_mode=ScopeMode.COMPANION,
            default_approval_mode=ApprovalMode.STEP,
            change_budget_json=DEFAULT_CHANGE_BUDGET.model_dump(mode="json"),
        )
        created = await self._preferences.create(preference)

        bind_context(user_id=str(user_id))
        logger.info("user_preferences.created", user_id=str(user_id))

        await self._preferences.session.refresh(created)
        return created

    async def update(
        self,
        user_id: UUID,
        body: UserPreferenceUpdateRequest,
    ) -> UserPreference:
        preference = await self.get_or_create(user_id)
        updates = body.model_dump(exclude_unset=True)

        if "change_budget" in updates:
            preference.change_budget_json = updates.pop("change_budget")

        for field, value in updates.items():
            setattr(preference, field, value)

        bind_context(user_id=str(user_id))
        logger.info(
            "user_preferences.updated",
            user_id=str(user_id),
            fields=sorted(body.model_dump(exclude_unset=True).keys()),
        )

        await self._preferences.session.flush()
        await self._preferences.session.refresh(preference)
        return preference
