from uuid import UUID

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import IntentDomain, OnboardingTaskType, TaskStatus
from app.repositories.task_repository import TaskRepository
from app.schemas.intent import ParsedIntent
from tests.conftest import auth_headers, register_user, register_user_with_api_key


async def _seed_task_with_intent(
    db_session: AsyncSession,
    user_id: str,
    *,
    status: TaskStatus = TaskStatus.CLARIFYING,
    missing_info: list[str] | None = None,
) -> str:
    uid = UUID(user_id)
    tasks = TaskRepository(db_session)
    task = await tasks.create(user_id=uid, raw_input="Add OAuth login support")
    task.status = status
    task.intent_json = ParsedIntent(
        goal="Add OAuth login support",
        complexity=3,
        domain=IntentDomain.CODE,
        task_type=OnboardingTaskType.FEATURE,
        missing_info=missing_info or ["Which auth provider should be used?"],
        sub_goals=["Add login route"],
        requires_codebase=True,
    ).model_dump(mode="json")
    await db_session.flush()
    return str(task.id)


@pytest.mark.asyncio
async def test_get_task_returns_status_and_parsed_intent(
    client: AsyncClient,
    db_session: AsyncSession,
):
    user_id, token, _, _ = await register_user(client)
    task_id = await _seed_task_with_intent(db_session, user_id)

    response = await client.get(
        f"/api/v1/tasks/{task_id}",
        headers=auth_headers(token),
    )

    assert response.status_code == 200
    body = response.json()
    assert body["id"] == task_id
    assert body["status"] == "clarifying"
    assert body["raw_input"] == "Add OAuth login support"
    assert body["parsed_intent"] is not None
    assert body["parsed_intent"]["goal"] == "Add OAuth login support"
    assert body["parsed_intent"]["domain"] == "code"
    assert body["parsed_intent"]["task_type"] == "feature"
    assert body["parsed_intent"]["missing_info"] == ["Which auth provider should be used?"]
    assert body["error_message"] is None


@pytest.mark.asyncio
async def test_get_task_without_intent_returns_null_parsed_intent(client: AsyncClient):
    _, token, _, _ = await register_user(client)

    created = await client.post(
        "/api/v1/tasks",
        headers=auth_headers(token),
        json={"raw_input": "Brand new task"},
    )
    task_id = created.json()["id"]

    response = await client.get(
        f"/api/v1/tasks/{task_id}",
        headers=auth_headers(token),
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "created"
    assert body["parsed_intent"] is None


@pytest.mark.asyncio
async def test_get_task_reflects_clarification_updates(client: AsyncClient, db_session: AsyncSession):
    user_id, token, _, _ = await register_user(client)
    task_id = await _seed_task_with_intent(db_session, user_id)

    await client.post(
        f"/api/v1/tasks/{task_id}/clarify",
        headers=auth_headers(token),
        json={"answers": {"Which auth provider should be used?": "Auth0"}},
    )

    response = await client.get(
        f"/api/v1/tasks/{task_id}",
        headers=auth_headers(token),
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "parsing"
    assert body["parsed_intent"]["missing_info"] == []
    assert body["parsed_intent"]["clarifications"]["Which auth provider should be used?"] == "Auth0"


@pytest.mark.asyncio
async def test_get_task_returns_404_for_foreign_task(client: AsyncClient, db_session: AsyncSession):
    owner_id, _, _, _ = await register_user(client)
    _, other_token, _, _ = await register_user(client)
    task_id = await _seed_task_with_intent(db_session, owner_id)

    response = await client.get(
        f"/api/v1/tasks/{task_id}",
        headers=auth_headers(other_token),
    )

    assert response.status_code == 404
    assert response.json()["error"] == "not_found"


@pytest.mark.asyncio
async def test_get_task_requires_auth(client: AsyncClient, db_session: AsyncSession):
    user_id, _, _, _ = await register_user(client)
    task_id = await _seed_task_with_intent(db_session, user_id)

    response = await client.get(f"/api/v1/tasks/{task_id}")

    assert response.status_code == 401


@pytest.mark.asyncio
async def test_get_task_works_with_api_key(client: AsyncClient, db_session: AsyncSession):
    user_id, api_key, _ = await register_user_with_api_key(client)
    task_id = await _seed_task_with_intent(db_session, user_id)

    response = await client.get(
        f"/api/v1/tasks/{task_id}",
        headers=auth_headers(api_key),
    )

    assert response.status_code == 200
    assert response.json()["parsed_intent"]["goal"] == "Add OAuth login support"


@pytest.mark.asyncio
async def test_get_task_returns_404_for_unknown_id(client: AsyncClient):
    _, token, _, _ = await register_user(client)

    response = await client.get(
        f"/api/v1/tasks/{UUID('00000000-0000-0000-0000-000000000001')}",
        headers=auth_headers(token),
    )

    assert response.status_code == 404
