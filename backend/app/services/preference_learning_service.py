from datetime import UTC, datetime, timedelta
from uuid import UUID

from app.core.enums import OutputStyle
from app.core.logging import bind_context, get_logger
from app.core.preference_presets import MAX_LEARNED_CONSTRAINT_LINES, MIN_LEARNING_INTERVAL_SECONDS
from app.db.models.user import UserPreference
from app.engines.preference_learning import DetectedPreferenceUpdates, analyze_feedback_patterns
from app.repositories.feedback_repository import FeedbackRepository
from app.schemas.feedback import FeedbackSignal
from app.schemas.preference_learning import PreferenceLearningResult
from app.schemas.user_preference import UserPreferenceUpdateRequest
from app.services.user_preference_service import UserPreferenceService

logger = get_logger(__name__)

_MAX_LEARNED_DOMAIN_TAGS = 20
_LEARNED_CONSTRAINT_PREFIX = "Learned from feedback:"


class PreferenceLearningService:
    def __init__(
        self,
        preference_service: UserPreferenceService,
        feedback_repository: FeedbackRepository,
    ) -> None:
        self._preferences = preference_service
        self._feedback = feedback_repository

    async def learn_from_feedback(
        self,
        user_id: UUID,
        signal: FeedbackSignal,
    ) -> PreferenceLearningResult:
        preference = await self._preferences.get_or_create(user_id)

        if not preference.auto_learn_preferences:
            bind_context(user_id=str(user_id))
            logger.info("preference_learning.skipped", user_id=str(user_id), reason="opt_out")
            return PreferenceLearningResult(applied=False, skipped_reason="auto_learn_disabled")

        if not self._learning_allowed(preference):
            bind_context(user_id=str(user_id))
            logger.info("preference_learning.skipped", user_id=str(user_id), reason="rate_limited")
            return PreferenceLearningResult(applied=False, skipped_reason="rate_limited")

        recent_feedback = await self._feedback.list_recent_for_user(user_id, limit=10)
        updates = analyze_feedback_patterns(
            OutputStyle(preference.output_style),
            signal,
            recent_feedback,
        )

        if not updates.has_changes():
            bind_context(user_id=str(user_id))
            logger.info("preference_learning.skipped", user_id=str(user_id), reason="no_patterns")
            return PreferenceLearningResult(applied=False)

        learned_tags, learned_constraints = self._build_learned_fields(preference, updates)

        await self._preferences.apply_learned_updates(
            user_id,
            output_style=updates.output_style,
            learned_domain_tags=learned_tags,
            learned_constraints=learned_constraints,
        )

        bind_context(user_id=str(user_id))
        logger.info(
            "preference_learning.applied",
            user_id=str(user_id),
            output_style=updates.output_style.value if updates.output_style else None,
            domain_tags_added=updates.domain_tags_add,
            constraints_added=len(updates.constraints_append),
        )

        return PreferenceLearningResult(
            applied=True,
            output_style=updates.output_style,
            domain_tags_added=updates.domain_tags_add,
            constraints_added=updates.constraints_append,
        )

    @staticmethod
    def _learning_allowed(preference: UserPreference) -> bool:
        if preference.last_learning_at is None:
            return True
        elapsed = datetime.now(UTC) - preference.last_learning_at
        return elapsed >= timedelta(seconds=MIN_LEARNING_INTERVAL_SECONDS)

    def _build_learned_fields(
        self,
        preference: UserPreference,
        updates: DetectedPreferenceUpdates,
    ) -> tuple[list[str], str | None]:
        merged_tags = list(
            dict.fromkeys([*(preference.learned_domain_tags or []), *updates.domain_tags_add])
        )[:_MAX_LEARNED_DOMAIN_TAGS]

        lines: list[str] = []
        if preference.learned_constraints:
            lines.extend(line for line in preference.learned_constraints.splitlines() if line.strip())

        for addition in updates.constraints_append:
            if addition not in lines:
                lines.append(addition)

        lines = lines[:MAX_LEARNED_CONSTRAINT_LINES]

        learned_constraints = "\n".join(lines) if lines else None
        return merged_tags, learned_constraints
