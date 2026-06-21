from uuid import UUID

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import OutputStyle
from app.repositories.feedback_repository import FeedbackRepository
from app.repositories.prompt_run_repository import PromptRunRepository
from app.repositories.task_repository import TaskRepository
from app.repositories.user_preference_repository import UserPreferenceRepository
from app.schemas.feedback import FeedbackSignal
from app.services.preference_learning_service import PreferenceLearningService
from app.services.user_preference_service import UserPreferenceService
from tests.conftest import register_user


async def _seed_feedback_history(
    db_session: AsyncSession,
    user_id: UUID,
    *,
    count: int,
    rating: int,
    user_edit: str,
) -> None:
    tasks = TaskRepository(db_session)
    runs = PromptRunRepository(db_session)
    feedback = FeedbackRepository(db_session)

    task = await tasks.create(user_id=user_id, raw_input="Improve auth middleware")
    run = await runs.create(user_id=user_id, task_id=task.id)

    for _ in range(count):
        await feedback.create(
            user_id=user_id,
            run_id=run.id,
            user_rating=rating,
            user_edit=user_edit,
            was_accepted=False,
        )


@pytest.mark.asyncio
async def test_learn_from_feedback_updates_preferences(
    client: AsyncClient,
    db_session: AsyncSession,
):
    user_id, _, _, _ = await register_user(client)
    uid = UUID(user_id)

    service = PreferenceLearningService(
        UserPreferenceService(UserPreferenceRepository(db_session)),
        FeedbackRepository(db_session),
    )

    result = await service.learn_from_feedback(
        uid,
        FeedbackSignal(
            user_rating=2,
            user_edit="Keep FastAPI changes minimal and add type hints.",
            was_accepted=False,
        ),
    )

    assert result.applied is True
    assert "python" in result.domain_tags_added

    prefs = UserPreferenceRepository(db_session)
    stored = await prefs.get_by_user_id(uid)
    assert stored is not None
    assert OutputStyle(stored.output_style) == OutputStyle.CONCISE
    assert "python" in stored.domain_tags
    assert "Learned from feedback:" in (stored.constraints or "")


@pytest.mark.asyncio
async def test_learn_from_feedback_applies_recurring_pattern_from_history(
    client: AsyncClient,
    db_session: AsyncSession,
):
    user_id, _, _, _ = await register_user(client)
    uid = UUID(user_id)

    await _seed_feedback_history(
        db_session,
        uid,
        count=2,
        rating=2,
        user_edit="Please add type hints",
    )

    service = PreferenceLearningService(
        UserPreferenceService(UserPreferenceRepository(db_session)),
        FeedbackRepository(db_session),
    )

    result = await service.learn_from_feedback(
        uid,
        FeedbackSignal(user_rating=2, user_edit="Still missing type hints", was_accepted=False),
    )

    assert result.applied is True
    assert "Prefer explicit type hints" in result.constraints_added

    stored = await UserPreferenceRepository(db_session).get_by_user_id(uid)
    assert "Prefer explicit type hints" in (stored.constraints or "")


@pytest.mark.asyncio
async def test_learn_from_feedback_noop_when_no_patterns(
    client: AsyncClient,
    db_session: AsyncSession,
):
    user_id, _, _, _ = await register_user(client)
    uid = UUID(user_id)

    service = PreferenceLearningService(
        UserPreferenceService(UserPreferenceRepository(db_session)),
        FeedbackRepository(db_session),
    )

    before = await UserPreferenceRepository(db_session).get_by_user_id(uid)
    assert before is not None
    original_style = before.output_style

    result = await service.learn_from_feedback(uid, FeedbackSignal())

    assert result.applied is False

    after = await UserPreferenceRepository(db_session).get_by_user_id(uid)
    assert after is not None
    assert after.output_style == original_style
