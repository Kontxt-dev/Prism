from datetime import UTC, datetime
from uuid import UUID

from app.core.enums import ApprovalMode, ExpertiseLevel, OutputStyle, PreferenceChangeSource, PreferencePresetId, ScopeMode
from app.core.logging import bind_context, get_logger
from app.core.preference_presets import PRESET_CATALOG
from app.core.scope_defaults import CHANGE_BUDGET_VERSION, DEFAULT_CHANGE_BUDGET
from app.db.models.user import UserPreference
from app.repositories.preference_audit_repository import PreferenceAuditRepository
from app.repositories.user_preference_repository import UserPreferenceRepository
from app.schemas.user_preference import UserPreferenceUpdateRequest

logger = get_logger(__name__)


class UserPreferenceService:
    def __init__(
        self,
        preference_repository: UserPreferenceRepository,
        audit_repository: PreferenceAuditRepository,
    ) -> None:
        self._preferences = preference_repository
        self._audit = audit_repository

    async def ensure_default_policy(self, user_id: UUID) -> UserPreference:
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
            learned_domain_tags=[],
            constraints=None,
            learned_constraints=None,
            default_mode=ScopeMode.COMPANION,
            default_approval_mode=ApprovalMode.STEP,
            change_budget_json=DEFAULT_CHANGE_BUDGET.model_dump(mode="json"),
            change_budget_version=CHANGE_BUDGET_VERSION,
            auto_learn_preferences=False,
            onboarding_skipped=False,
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
        *,
        source: PreferenceChangeSource = PreferenceChangeSource.MANUAL,
        project_id: UUID | None = None,
    ) -> UserPreference:
        preference = await self.get_or_create(user_id)
        updates = body.model_dump(exclude_unset=True)

        if not updates:
            return preference

        changed_fields: dict = {}
        if "change_budget" in body.model_dump(exclude_unset=True):
            budget = body.change_budget.model_dump(mode="json") if body.change_budget else None
            preference.change_budget_json = budget
            preference.change_budget_version = CHANGE_BUDGET_VERSION
            changed_fields["change_budget"] = budget
            updates.pop("change_budget", None)

        for field, value in updates.items():
            old_value = getattr(preference, field)
            if old_value != value:
                changed_fields[field] = {"old": old_value, "new": value}
            setattr(preference, field, value)

        if changed_fields:
            await self.record_audit(user_id, source, changed_fields, project_id)

        bind_context(user_id=str(user_id))
        logger.info(
            "user_preferences.updated",
            user_id=str(user_id),
            source=source.value,
            fields=sorted(changed_fields.keys()),
        )

        await self._preferences.session.flush()
        await self._preferences.session.refresh(preference)
        return preference

    async def mark_onboarding_complete(self, user_id: UUID, *, skipped: bool = False) -> UserPreference:
        preference = await self.get_or_create(user_id)
        preference.onboarding_completed_at = datetime.now(UTC)
        preference.onboarding_skipped = skipped

        await self.record_audit(
            user_id,
            PreferenceChangeSource.ONBOARDING_SKIP if skipped else PreferenceChangeSource.ONBOARDING,
            {
                "onboarding_completed_at": preference.onboarding_completed_at.isoformat(),
                "onboarding_skipped": skipped,
            },
        )
        await self._preferences.session.flush()
        await self._preferences.session.refresh(preference)
        return preference

    async def reset_learned_preferences(self, user_id: UUID) -> UserPreference:
        preference = await self.get_or_create(user_id)
        preference.learned_domain_tags = []
        preference.learned_constraints = None
        preference.last_learning_at = None

        await self.record_audit(
            user_id,
            PreferenceChangeSource.RESET_LEARNED,
            {"learned_domain_tags": [], "learned_constraints": None},
        )
        await self._preferences.session.flush()
        await self._preferences.session.refresh(preference)
        return preference

    async def reset_to_safe_defaults(self, user_id: UUID) -> UserPreference:
        preference = await self.get_or_create(user_id)
        preference.output_style = OutputStyle.BALANCED
        preference.expertise_level = ExpertiseLevel.INTERMEDIATE
        preference.domain_tags = []
        preference.learned_domain_tags = []
        preference.constraints = None
        preference.learned_constraints = None
        preference.default_mode = ScopeMode.COMPANION
        preference.default_approval_mode = ApprovalMode.STEP
        preference.change_budget_json = DEFAULT_CHANGE_BUDGET.model_dump(mode="json")
        preference.change_budget_version = CHANGE_BUDGET_VERSION
        preference.active_preset = None
        preference.last_learning_at = None

        await self.record_audit(
            user_id,
            PreferenceChangeSource.RESET_DEFAULTS,
            {"reset": "safe_defaults"},
        )
        await self._preferences.session.flush()
        await self._preferences.session.refresh(preference)
        return preference

    async def apply_preset(self, user_id: UUID, preset_id: PreferencePresetId) -> UserPreference:
        preset = PRESET_CATALOG[preset_id]
        body = UserPreferenceUpdateRequest(
            output_style=preset.output_style,
            expertise_level=preset.expertise_level,
            default_mode=preset.default_mode,
            default_approval_mode=preset.default_approval_mode,
            change_budget=preset.change_budget,
        )
        preference = await self.update(user_id, body, source=PreferenceChangeSource.PRESET)
        preference.active_preset = preset_id.value
        await self._preferences.session.flush()
        await self._preferences.session.refresh(preference)
        return preference

    async def apply_learned_updates(
        self,
        user_id: UUID,
        *,
        output_style: OutputStyle | None,
        learned_domain_tags: list[str],
        learned_constraints: str | None,
    ) -> UserPreference:
        preference = await self.get_or_create(user_id)
        changed_fields: dict = {}

        if output_style is not None and preference.output_style != output_style:
            changed_fields["output_style"] = {"old": preference.output_style, "new": output_style.value}
            preference.output_style = output_style

        if learned_domain_tags != list(preference.learned_domain_tags or []):
            changed_fields["learned_domain_tags"] = learned_domain_tags
            preference.learned_domain_tags = learned_domain_tags

        if learned_constraints != preference.learned_constraints:
            changed_fields["learned_constraints"] = learned_constraints
            preference.learned_constraints = learned_constraints

        preference.last_learning_at = datetime.now(UTC)
        changed_fields["last_learning_at"] = preference.last_learning_at.isoformat()

        await self.record_audit(user_id, PreferenceChangeSource.LEARNING, changed_fields)
        await self._preferences.session.flush()
        await self._preferences.session.refresh(preference)
        return preference

    async def record_audit(
        self,
        user_id: UUID,
        source: PreferenceChangeSource,
        changed_fields: dict,
        project_id: UUID | None = None,
    ) -> None:
        if not changed_fields:
            return
        await self._audit.create_entry(
            user_id=user_id,
            source=source.value,
            changed_fields=changed_fields,
            project_id=project_id,
        )
