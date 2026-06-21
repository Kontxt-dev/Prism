from uuid import UUID

from app.core.enums import OutputStyle
from app.core.logging import bind_context, get_logger
from app.db.models.user import UserPreference
from app.engines.preference_learning import DetectedPreferenceUpdates, analyze_feedback_patterns
from app.repositories.feedback_repository import FeedbackRepository
from app.schemas.feedback import FeedbackSignal
from app.schemas.preference_learning import PreferenceLearningResult
from app.schemas.user_preference import UserPreferenceUpdateRequest
from app.services.user_preference_service import UserPreferenceService

logger = get_logger(__name__)

_MAX_DOMAIN_TAGS = 20
_MAX_CONSTRAINTS_LENGTH = 4000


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

        update_request = self._build_update_request(preference, updates)
        await self._preferences.update(user_id, update_request)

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

    def _build_update_request(
        self,
        preference: UserPreference,
        updates: DetectedPreferenceUpdates,
    ) -> UserPreferenceUpdateRequest:
        body = UserPreferenceUpdateRequest()

        if updates.output_style is not None:
            body.output_style = updates.output_style

        if updates.domain_tags_add:
            merged_tags = list(
                dict.fromkeys([*(preference.domain_tags or []), *updates.domain_tags_add])
            )
            body.domain_tags = merged_tags[:_MAX_DOMAIN_TAGS]

        if updates.constraints_append:
            body.constraints = self._merge_constraints(preference.constraints, updates.constraints_append)

        return body

    @staticmethod
    def _merge_constraints(existing: str | None, additions: list[str]) -> str | None:
        lines: list[str] = []
        if existing:
            lines.extend(line for line in existing.splitlines() if line.strip())

        for addition in additions:
            if addition not in lines:
                lines.append(addition)

        merged = "\n".join(lines)
        if not merged:
            return None
        return merged[:_MAX_CONSTRAINTS_LENGTH]
