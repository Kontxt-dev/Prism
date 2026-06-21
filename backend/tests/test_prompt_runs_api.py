from uuid import UUID

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import ApprovalMode, RunStatus, ScopeMode
from app.repositories.prompt_run_repository import PromptRunRepository
from app.repositories.task_repository import TaskRepository
from tests.conftest import auth_headers, register_user, register_user_with_api_key


async def _create_task(client: AsyncClient, token: str, raw_input: str = "Add OAuth login") -> str:
    response = await client.post(
        "/api/v1/tasks",
        headers=auth_headers(token),
        json={"raw_input": raw_input},
    )
    assert response.status_code == 201
    return response.json()["id"]


@pytest.mark.asyncio
async def test_create_prompt_run_returns_201_with_scope_policy(client: AsyncClient):
    _, token, _, _ = await register_user(client)
    task_id = await _create_task(client, token)

    response = await client.post(
        f"/api/v1/tasks/{task_id}/runs",
        headers=auth_headers(token),
        json={},
    )

    assert response.status_code == 201
    body = response.json()
    assert body["task_id"] == task_id
    assert body["status"] == "pending"
    assert body["approval_mode"] == "step"
    assert body["scope_policy"] is not None
    assert body["scope_policy"]["mode"] == ScopeMode.COMPANION.value
    assert body["scope_policy"]["change_budget"]["max_files_to_edit"] == 3
    assert body["graph_json"] is None
    assert "id" in body


@pytest.mark.asyncio
async def test_create_prompt_run_uses_default_approval_mode_from_preferences(
    client: AsyncClient,
):
    _, token, _, _ = await register_user(client)

    await client.patch(
        "/api/v1/users/me/preferences",
        headers=auth_headers(token),
        json={"default_approval_mode": "full"},
    )

    task_id = await _create_task(client, token)
    response = await client.post(
        f"/api/v1/tasks/{task_id}/runs",
        headers=auth_headers(token),
        json={},
    )

    assert response.status_code == 201
    assert response.json()["approval_mode"] == "full"


@pytest.mark.asyncio
async def test_create_prompt_run_accepts_approval_mode_override(client: AsyncClient):
    _, token, _, _ = await register_user(client)
    task_id = await _create_task(client, token)

    response = await client.post(
        f"/api/v1/tasks/{task_id}/runs",
        headers=auth_headers(token),
        json={"approval_mode": "auto"},
    )

    assert response.status_code == 201
    assert response.json()["approval_mode"] == "auto"


@pytest.mark.asyncio
async def test_create_prompt_run_persists_graph_json(client: AsyncClient):
    _, token, _, _ = await register_user(client)
    task_id = await _create_task(client, token)
    graph = {"nodes": [{"id": "inspect-1", "type": "inspect"}], "edges": []}

    response = await client.post(
        f"/api/v1/tasks/{task_id}/runs",
        headers=auth_headers(token),
        json={"graph_json": graph},
    )

    assert response.status_code == 201
    assert response.json()["graph_json"] == graph


@pytest.mark.asyncio
async def test_create_prompt_run_persists_preference_snapshot(
    client: AsyncClient,
    db_session: AsyncSession,
):
    user_id, token, _, _ = await register_user(client)
    task_id = await _create_task(client, token)

    response = await client.post(
        f"/api/v1/tasks/{task_id}/runs",
        headers=auth_headers(token),
        json={},
    )
    run_id = UUID(response.json()["id"])

    stored = await PromptRunRepository(db_session).get_by_id_for_user(run_id, UUID(user_id))
    assert stored is not None
    assert stored.scope_policy_json is not None
    assert stored.scope_policy_json["mode"] == ScopeMode.COMPANION.value
    assert stored.user_preferences_json is not None
    assert stored.user_preferences_json["default_mode"] == ScopeMode.COMPANION.value
    assert stored.status == RunStatus.PENDING


@pytest.mark.asyncio
async def test_create_prompt_run_returns_404_for_foreign_task(
    client: AsyncClient,
    db_session: AsyncSession,
):
    owner_id, _, _, _ = await register_user(client)
    _, other_token, _, _ = await register_user(client)

    task = await TaskRepository(db_session).create(
        user_id=UUID(owner_id),
        raw_input="Private task",
    )

    response = await client.post(
        f"/api/v1/tasks/{task.id}/runs",
        headers=auth_headers(other_token),
        json={},
    )

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_create_prompt_run_requires_auth(client: AsyncClient):
    _, token, _, _ = await register_user(client)
    task_id = await _create_task(client, token)

    response = await client.post(
        f"/api/v1/tasks/{task_id}/runs",
        json={},
    )

    assert response.status_code == 401


@pytest.mark.asyncio
async def test_create_prompt_run_works_with_api_key(client: AsyncClient):
    _, api_key, _ = await register_user_with_api_key(client)

    created = await client.post(
        "/api/v1/tasks",
        headers=auth_headers(api_key),
        json={"raw_input": "Run via API key"},
    )
    task_id = created.json()["id"]

    response = await client.post(
        f"/api/v1/tasks/{task_id}/runs",
        headers=auth_headers(api_key),
        json={},
    )

    assert response.status_code == 201
    assert response.json()["task_id"] == task_id


@pytest.mark.asyncio
async def test_create_multiple_runs_for_same_task(client: AsyncClient, db_session: AsyncSession):
    user_id, token, _, _ = await register_user(client)
    task_id = await _create_task(client, token)

    first = await client.post(
        f"/api/v1/tasks/{task_id}/runs",
        headers=auth_headers(token),
        json={},
    )
    second = await client.post(
        f"/api/v1/tasks/{task_id}/runs",
        headers=auth_headers(token),
        json={},
    )

    assert first.status_code == 201
    assert second.status_code == 201
    assert first.json()["id"] != second.json()["id"]

    runs = await PromptRunRepository(db_session).list_for_task(UUID(task_id), UUID(user_id))
    assert len(runs) == 2
