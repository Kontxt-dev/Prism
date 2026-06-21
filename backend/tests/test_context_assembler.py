from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import OutputStyle, ScopeMode
from app.repositories.user_preference_repository import UserPreferenceRepository
from app.services.context_assembler import ContextAssembler
from app.services.user_preference_service import UserPreferenceService
from tests.conftest import auth_headers, register_user


@pytest.fixture
def preference_repository() -> AsyncMock:
    return AsyncMock()


@pytest.fixture
def preference_service(preference_repository: AsyncMock) -> UserPreferenceService:
    return UserPreferenceService(preference_repository)


@pytest.fixture
def context_assembler(preference_service: UserPreferenceService) -> ContextAssembler:
    return ContextAssembler(preference_service)


@pytest.mark.asyncio
async def test_load_layer3_user_preferences_delegates_to_repository(
    context_assembler: ContextAssembler,
    preference_repository: AsyncMock,
):
    user_id = uuid4()
    from app.db.models.user import UserPreference
    from app.core.enums import ApprovalMode, ExpertiseLevel

    preference_repository.get_by_user_id.return_value = UserPreference(
        user_id=user_id,
        output_style=OutputStyle.CONCISE,
        expertise_level=ExpertiseLevel.SENIOR,
        domain_tags=["fix"],
        default_mode=ScopeMode.COMPANION,
        default_approval_mode=ApprovalMode.STEP,
        change_budget_json={
            "max_files_to_edit": 2,
            "max_new_files": 0,
            "refactor_level": "none",
            "must_follow_existing": True,
            "architecture_changes": False,
        },
    )

    layer3 = await context_assembler.load_layer3_user_preferences(user_id)

    assert layer3.output_style == OutputStyle.CONCISE
    assert layer3.expertise_level == ExpertiseLevel.SENIOR
    assert layer3.domain_tags == ["fix"]


@pytest.mark.asyncio
async def test_bootstrap_run_context_includes_preferences_and_scope_policy(
    client: AsyncClient,
    db_session: AsyncSession,
):
    user_id, token, _, _ = await register_user(client)

    await client.post(
        "/api/v1/users/me/onboarding",
        headers=auth_headers(token),
        json={
            "task_type": "fix",
            "existing_code": "cursor",
            "carefulness": "normal",
            "project_connection": "bridge",
        },
    )

    assembler = ContextAssembler(UserPreferenceService(UserPreferenceRepository(db_session)))
    run_id = uuid4()
    session_id = uuid4()

    ctx = await assembler.bootstrap_run_context(
        user_id=UUID(user_id),
        run_id=run_id,
        session_id=session_id,
        original_input="Add refresh token support",
    )

    assert ctx.run_id == run_id
    assert ctx.session_id == session_id
    assert str(ctx.user_id) == user_id
    assert ctx.original_input == "Add refresh token support"
    assert ctx.user_preferences.output_style == OutputStyle.CONCISE
    assert ctx.scope_policy.mode == ScopeMode.INDEXED
    assert ctx.scope_policy.change_budget.max_files_to_edit == 2
    assert "Output style: concise" in ctx.optimizer_style_hints()
    assert "Architecture changes forbidden" in ctx.scope_guard_constraints()


@pytest.mark.asyncio
async def test_bootstrap_run_context_uses_defaults_for_new_user(
    client: AsyncClient,
    db_session: AsyncSession,
):
    user_id, _, _, _ = await register_user(client)

    assembler = ContextAssembler(UserPreferenceService(UserPreferenceRepository(db_session)))
    ctx = await assembler.bootstrap_run_context(
        user_id=UUID(user_id),
        run_id=uuid4(),
    )

    assert ctx.user_preferences.default_mode == ScopeMode.COMPANION
    assert ctx.scope_policy.mode == ScopeMode.COMPANION
    assert ctx.scope_policy.max_prompts == 3
