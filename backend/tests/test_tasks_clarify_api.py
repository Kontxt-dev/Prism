from uuid import UUID

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import IntentDomain, OnboardingTaskType, TaskStatus
from app.repositories.task_repository import TaskRepository
from app.schemas.intent import ParsedIntent
from tests.conftest import auth_headers, register_user


async def _seed_clarifying_task(
    db_session: AsyncSession,
    user_id: str,
    *,
    missing_info: list[str] | None = None,
    clarifications: dict[str, str] | None = None,
) -> str:
    uid = UUID(user_id)
    tasks = TaskRepository(db_session)
    task = await tasks.create(user_id=uid, raw_input="Add OAuth login support")
    task.status = TaskStatus.CLARIFYING
    task.intent_json = ParsedIntent(
        goal="Add OAuth login support",
        complexity=3,
        domain=IntentDomain.CODE,
        task_type=OnboardingTaskType.FEATURE,
        missing_info=missing_info
        or [
            "Which auth provider should be used?",
            "What is the target deployment environment?",
        ],
        sub_goals=["Add login route"],
        requires_codebase=True,
        clarifications=clarifications or {},
    ).model_dump(mode="json")
    await db_session.flush()
    return str(task.id)


@pytest.mark.asyncio
async def test_clarify_task_merges_partial_answers(client: AsyncClient, db_session: AsyncSession):
    user_id, token, _, _ = await register_user(client)
    task_id = await _seed_clarifying_task(db_session, user_id)

    response = await client.post(
        f"/api/v1/tasks/{task_id}/clarify",
        headers=auth_headers(token),
        json={"answers": {"Which auth provider should be used?": "Auth0"}},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "clarifying"
    assert body["intent_json"]["clarifications"]["Which auth provider should be used?"] == "Auth0"
    assert body["intent_json"]["missing_info"] == ["What is the target deployment environment?"]


@pytest.mark.asyncio
async def test_clarify_task_completes_and_marks_parsing(client: AsyncClient, db_session: AsyncSession):
    user_id, token, _, _ = await register_user(client)
    task_id = await _seed_clarifying_task(
        db_session,
        user_id,
        missing_info=["Which auth provider should be used?"],
        clarifications={"What is the target deployment environment?": "Production AWS"},
    )

    response = await client.post(
        f"/api/v1/tasks/{task_id}/clarify",
        headers=auth_headers(token),
        json={"answers": {"Which auth provider should be used?": "Auth0"}},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "parsing"
    assert body["intent_json"]["missing_info"] == []
    assert body["intent_json"]["clarifications"]["Which auth provider should be used?"] == "Auth0"


@pytest.mark.asyncio
async def test_clarify_task_rejects_unknown_question(client: AsyncClient, db_session: AsyncSession):
    user_id, token, _, _ = await register_user(client)
    task_id = await _seed_clarifying_task(db_session, user_id)

    response = await client.post(
        f"/api/v1/tasks/{task_id}/clarify",
        headers=auth_headers(token),
        json={"answers": {"Which database engine?": "Postgres"}},
    )

    assert response.status_code == 422
    assert response.json()["error"] == "validation_error"


@pytest.mark.asyncio
async def test_clarify_task_rejects_wrong_status(client: AsyncClient, db_session: AsyncSession):
    user_id, token, _, _ = await register_user(client)

    created = await client.post(
        "/api/v1/tasks",
        headers=auth_headers(token),
        json={"raw_input": "Still at created status"},
    )
    task_id = created.json()["id"]

    response = await client.post(
        f"/api/v1/tasks/{task_id}/clarify",
        headers=auth_headers(token),
        json={"answers": {"Which auth provider should be used?": "Auth0"}},
    )

    assert response.status_code == 422
    assert "not awaiting clarification" in response.json()["message"]


@pytest.mark.asyncio
async def test_clarify_task_returns_404_for_foreign_task(client: AsyncClient, db_session: AsyncSession):
    owner_id, _, _, _ = await register_user(client)
    _, other_token, _, _ = await register_user(client)
    task_id = await _seed_clarifying_task(db_session, owner_id)

    response = await client.post(
        f"/api/v1/tasks/{task_id}/clarify",
        headers=auth_headers(other_token),
        json={"answers": {"Which auth provider should be used?": "Auth0"}},
    )

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_clarify_task_requires_auth(client: AsyncClient, db_session: AsyncSession):
    user_id, token, _, _ = await register_user(client)
    task_id = await _seed_clarifying_task(db_session, user_id)

    response = await client.post(
        f"/api/v1/tasks/{task_id}/clarify",
        json={"answers": {"Which auth provider should be used?": "Auth0"}},
    )

    assert response.status_code == 401


@pytest.mark.asyncio
async def test_clarify_task_persists_merged_intent(client: AsyncClient, db_session: AsyncSession):
    user_id, token, _, _ = await register_user(client)
    task_id = await _seed_clarifying_task(db_session, user_id)

    await client.post(
        f"/api/v1/tasks/{task_id}/clarify",
        headers=auth_headers(token),
        json={"answers": {"Which auth provider should be used?": "Auth0"}},
    )

    stored = await TaskRepository(db_session).get_by_id_for_user(UUID(task_id), UUID(user_id))
    assert stored is not None
    assert stored.status == TaskStatus.CLARIFYING
    assert stored.intent_json is not None
    assert stored.intent_json["clarifications"]["Which auth provider should be used?"] == "Auth0"
