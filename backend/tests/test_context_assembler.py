from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import ApprovalMode, ExpertiseLevel, OutputStyle, ScopeMode
from app.db.models.user import UserPreference
from app.repositories.preference_audit_repository import PreferenceAuditRepository
from app.repositories.project_preference_repository import ProjectPreferenceRepository
from app.repositories.project_repository import ProjectRepository
from app.repositories.prompt_run_repository import PromptRunRepository
from app.repositories.task_repository import TaskRepository
from app.repositories.user_preference_repository import UserPreferenceRepository
from app.services.context_assembler import ContextAssembler
from app.services.user_preference_service import UserPreferenceService
from tests.conftest import auth_headers, register_user


@pytest.fixture
def preference_service() -> AsyncMock:
    return AsyncMock(spec=UserPreferenceService)


@pytest.fixture
def project_repository() -> AsyncMock:
    return AsyncMock()


@pytest.fixture
def project_preference_repository() -> AsyncMock:
    return AsyncMock()


@pytest.fixture
def prompt_run_repository() -> AsyncMock:
    return AsyncMock()


@pytest.fixture
def context_assembler(
    preference_service: AsyncMock,
    project_repository: AsyncMock,
    project_preference_repository: AsyncMock,
    prompt_run_repository: AsyncMock,
) -> ContextAssembler:
    return ContextAssembler(
        preference_service,
        project_repository,
        project_preference_repository,
        prompt_run_repository,
    )


@pytest.mark.asyncio
async def test_load_layer3_user_preferences_merges_manual_and_learned(
    context_assembler: ContextAssembler,
    preference_service: AsyncMock,
    project_repository: AsyncMock,
    project_preference_repository: AsyncMock,
):
    user_id = uuid4()
    preference_service.get_or_create.return_value = UserPreference(
        user_id=user_id,
        output_style=OutputStyle.CONCISE,
        expertise_level=ExpertiseLevel.SENIOR,
        domain_tags=["feature"],
        learned_domain_tags=["python"],
        constraints="Prefer type hints.",
        learned_constraints="Prefer explicit type hints",
        default_mode=ScopeMode.COMPANION,
        default_approval_mode=ApprovalMode.STEP,
        change_budget_json={
            "max_files_to_edit": 2,
            "max_new_files": 0,
            "refactor_level": "none",
            "must_follow_existing": True,
            "architecture_changes": False,
        },
        change_budget_version=1,
    )
    project_repository.get_by_id_for_user.return_value = None

    layer3 = await context_assembler.load_layer3_user_preferences(user_id)

    assert layer3.output_style == OutputStyle.CONCISE
    assert layer3.domain_tags == ["feature", "python"]
    assert "Prefer type hints." in (layer3.custom_constraints or "")
    assert "Prefer explicit type hints" in (layer3.custom_constraints or "")
    project_preference_repository.get_by_project_id.assert_not_awaited()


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

    assembler = ContextAssembler(
        UserPreferenceService(UserPreferenceRepository(db_session), PreferenceAuditRepository(db_session)),
        ProjectRepository(db_session),
        ProjectPreferenceRepository(db_session),
        PromptRunRepository(db_session),
    )
    run_id = uuid4()
    session_id = uuid4()

    ctx = await assembler.bootstrap_run_context(
        user_id=UUID(user_id),
        run_id=run_id,
        session_id=session_id,
        original_input="Add refresh token support",
        persist_snapshot=False,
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

    assembler = ContextAssembler(
        UserPreferenceService(UserPreferenceRepository(db_session), PreferenceAuditRepository(db_session)),
        ProjectRepository(db_session),
        ProjectPreferenceRepository(db_session),
        PromptRunRepository(db_session),
    )
    ctx = await assembler.bootstrap_run_context(
        user_id=UUID(user_id),
        run_id=uuid4(),
        persist_snapshot=False,
    )

    assert ctx.user_preferences.default_mode == ScopeMode.COMPANION
    assert ctx.scope_policy.mode == ScopeMode.COMPANION
    assert ctx.scope_policy.max_prompts == 3


@pytest.mark.asyncio
async def test_bootstrap_run_context_persists_preference_snapshot(
    client: AsyncClient,
    db_session: AsyncSession,
):
    user_id, _, _, _ = await register_user(client)
    uid = UUID(user_id)

    tasks = TaskRepository(db_session)
    runs = PromptRunRepository(db_session)
    task = await tasks.create(user_id=uid, raw_input="Improve auth middleware")
    run = await runs.create(user_id=uid, task_id=task.id)

    assembler = ContextAssembler(
        UserPreferenceService(UserPreferenceRepository(db_session), PreferenceAuditRepository(db_session)),
        ProjectRepository(db_session),
        ProjectPreferenceRepository(db_session),
        PromptRunRepository(db_session),
    )

    await assembler.bootstrap_run_context(
        user_id=uid,
        run_id=run.id,
        original_input="Improve auth middleware",
        persist_snapshot=True,
    )

    stored = await runs.get_by_id_for_user(run.id, uid)
    assert stored is not None
    assert stored.user_preferences_json is not None
    assert stored.user_preferences_json["default_mode"] == ScopeMode.COMPANION.value
    assert stored.scope_policy_json is not None
