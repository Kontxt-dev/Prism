from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.core.enums import ApprovalMode, ExpertiseLevel, OutputStyle, RefactorLevel, ScopeMode
from app.db.models.user import UserPreference
from app.core.scope_defaults import DEFAULT_CHANGE_BUDGET
from app.schemas.change_budget import ChangeBudget
from app.schemas.user_preference import UserPreferenceUpdateRequest
from app.services.user_preference_service import UserPreferenceService


@pytest.fixture
def preference_repository() -> AsyncMock:
    return AsyncMock()


@pytest.fixture
def audit_repository() -> AsyncMock:
    return AsyncMock()


@pytest.fixture
def preference_service(preference_repository: AsyncMock, audit_repository: AsyncMock) -> UserPreferenceService:
    return UserPreferenceService(preference_repository, audit_repository)


@pytest.mark.asyncio
async def test_ensure_default_policy_delegates_to_get_or_create(
    preference_service: UserPreferenceService,
    preference_repository: AsyncMock,
):
    user_id = uuid4()
    existing = UserPreference(user_id=user_id, output_style=OutputStyle.CONCISE)
    preference_repository.get_by_user_id.return_value = existing

    result = await preference_service.ensure_default_policy(user_id)

    assert result is existing
    preference_repository.create.assert_not_awaited()


@pytest.mark.asyncio
async def test_get_or_create_returns_existing(
    preference_service: UserPreferenceService,
    preference_repository: AsyncMock,
):
    user_id = uuid4()
    existing = UserPreference(user_id=user_id, output_style=OutputStyle.CONCISE)
    preference_repository.get_by_user_id.return_value = existing

    result = await preference_service.get_or_create(user_id)

    assert result is existing
    preference_repository.create.assert_not_awaited()


@pytest.mark.asyncio
async def test_get_or_create_creates_defaults(
    preference_service: UserPreferenceService,
    preference_repository: AsyncMock,
):
    user_id = uuid4()
    preference_repository.get_by_user_id.return_value = None

    async def capture_create(preference: UserPreference) -> UserPreference:
        return preference

    preference_repository.create.side_effect = capture_create

    result = await preference_service.get_or_create(user_id)

    preference_repository.create.assert_awaited_once()
    assert result.user_id == user_id
    assert result.output_style == OutputStyle.BALANCED
    assert result.expertise_level == ExpertiseLevel.INTERMEDIATE
    assert result.default_mode == ScopeMode.COMPANION
    assert result.default_approval_mode == ApprovalMode.STEP
    assert result.change_budget_json == DEFAULT_CHANGE_BUDGET.model_dump(mode="json")


@pytest.mark.asyncio
async def test_update_applies_partial_fields(
    preference_service: UserPreferenceService,
    preference_repository: AsyncMock,
):
    user_id = uuid4()
    preference = UserPreference(
        user_id=user_id,
        output_style=OutputStyle.BALANCED,
        expertise_level=ExpertiseLevel.INTERMEDIATE,
        domain_tags=["python"],
        default_mode=ScopeMode.COMPANION,
        default_approval_mode=ApprovalMode.STEP,
        change_budget_json=DEFAULT_CHANGE_BUDGET.model_dump(mode="json"),
    )
    preference_repository.get_by_user_id.return_value = preference

    updated = await preference_service.update(
        user_id,
        UserPreferenceUpdateRequest(
            output_style=OutputStyle.DETAILED,
            domain_tags=["python", "fastapi"],
        ),
    )

    assert updated.output_style == OutputStyle.DETAILED
    assert updated.domain_tags == ["python", "fastapi"]
    assert updated.expertise_level == ExpertiseLevel.INTERMEDIATE
    preference_repository.session.flush.assert_awaited_once()


@pytest.mark.asyncio
async def test_update_replaces_change_budget(
    preference_service: UserPreferenceService,
    preference_repository: AsyncMock,
):
    user_id = uuid4()
    preference = UserPreference(
        user_id=user_id,
        output_style=OutputStyle.BALANCED,
        expertise_level=ExpertiseLevel.INTERMEDIATE,
        domain_tags=[],
        default_mode=ScopeMode.COMPANION,
        default_approval_mode=ApprovalMode.STEP,
        change_budget_json=DEFAULT_CHANGE_BUDGET.model_dump(mode="json"),
    )
    preference_repository.get_by_user_id.return_value = preference

    new_budget = ChangeBudget(
        max_files_to_edit=5,
        max_new_files=1,
        refactor_level=RefactorLevel.LIGHT,
        must_follow_existing=False,
        architecture_changes=True,
    )

    updated = await preference_service.update(
        user_id,
        UserPreferenceUpdateRequest(change_budget=new_budget),
    )

    assert updated.change_budget_json == new_budget.model_dump(mode="json")
