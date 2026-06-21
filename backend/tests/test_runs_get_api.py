from decimal import Decimal
from uuid import UUID

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import NodeStatus, NodeType, ScopeMode
from app.db.models.pipeline import PromptNode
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


async def _create_run(
    client: AsyncClient,
    token: str,
    task_id: str,
    *,
    graph_json: dict | None = None,
) -> str:
    payload: dict = {}
    if graph_json is not None:
        payload["graph_json"] = graph_json

    response = await client.post(
        f"/api/v1/tasks/{task_id}/runs",
        headers=auth_headers(token),
        json=payload,
    )
    assert response.status_code == 201
    return response.json()["id"]


async def _seed_nodes(db_session: AsyncSession, run_id: UUID) -> list[PromptNode]:
    nodes = [
        PromptNode(
            run_id=run_id,
            node_key="inspect-1",
            name="Inspect auth module",
            node_type=NodeType.INSPECT,
            original_prompt="Review auth files",
            optimized_prompt="Inspect src/auth/*.py for OAuth patterns",
            target_files=["src/auth/oauth.py"],
            model="gpt-4.1",
            result_text="Found OAuth stub",
            quality_score=Decimal("0.875"),
            tokens_used=420,
            latency_ms=1200,
            status=NodeStatus.COMPLETED,
            exec_order=1,
        ),
        PromptNode(
            run_id=run_id,
            node_key="implement-1",
            name="Implement OAuth flow",
            node_type=NodeType.IMPLEMENT,
            original_prompt="Add OAuth login",
            optimized_prompt="Implement Auth0 callback in src/auth/oauth.py",
            target_files=["src/auth/oauth.py", "src/routes/login.py"],
            status=NodeStatus.PENDING,
            exec_order=2,
        ),
    ]
    for node in nodes:
        db_session.add(node)
    await db_session.flush()
    return nodes


@pytest.mark.asyncio
async def test_get_prompt_run_returns_status_and_graph(client: AsyncClient):
    _, token, _, _ = await register_user(client)
    task_id = await _create_task(client, token)
    graph = {"nodes": [{"id": "inspect-1", "type": "inspect"}], "edges": []}
    run_id = await _create_run(client, token, task_id, graph_json=graph)

    response = await client.get(
        f"/api/v1/runs/{run_id}",
        headers=auth_headers(token),
    )

    assert response.status_code == 200
    body = response.json()
    assert body["id"] == run_id
    assert body["task_id"] == task_id
    assert body["status"] == "pending"
    assert body["approval_mode"] == "step"
    assert body["graph_json"] == graph
    assert body["scope_policy"] is not None
    assert body["scope_policy"]["mode"] == ScopeMode.COMPANION.value
    assert body["error_message"] is None


@pytest.mark.asyncio
async def test_get_prompt_run_returns_404_for_foreign_run(
    client: AsyncClient,
    db_session: AsyncSession,
):
    owner_id, _, _, _ = await register_user(client)
    _, other_token, _, _ = await register_user(client)

    task = await TaskRepository(db_session).create(
        user_id=UUID(owner_id),
        raw_input="Private task",
    )
    run = await PromptRunRepository(db_session).create(
        user_id=UUID(owner_id),
        task_id=task.id,
    )

    response = await client.get(
        f"/api/v1/runs/{run.id}",
        headers=auth_headers(other_token),
    )

    assert response.status_code == 404
    assert response.json()["error"] == "not_found"


@pytest.mark.asyncio
async def test_get_prompt_run_requires_auth(client: AsyncClient):
    _, token, _, _ = await register_user(client)
    task_id = await _create_task(client, token)
    run_id = await _create_run(client, token, task_id)

    response = await client.get(f"/api/v1/runs/{run_id}")

    assert response.status_code == 401


@pytest.mark.asyncio
async def test_get_prompt_run_works_with_api_key(client: AsyncClient):
    _, api_key, _ = await register_user_with_api_key(client)

    created = await client.post(
        "/api/v1/tasks",
        headers=auth_headers(api_key),
        json={"raw_input": "Run via API key"},
    )
    task_id = created.json()["id"]
    run_id = await _create_run(client, api_key, task_id)

    response = await client.get(
        f"/api/v1/runs/{run_id}",
        headers=auth_headers(api_key),
    )

    assert response.status_code == 200
    assert response.json()["id"] == run_id


@pytest.mark.asyncio
async def test_get_prompt_run_returns_404_for_unknown_id(client: AsyncClient):
    _, token, _, _ = await register_user(client)

    response = await client.get(
        f"/api/v1/runs/{UUID('00000000-0000-0000-0000-000000000001')}",
        headers=auth_headers(token),
    )

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_list_prompt_run_nodes_returns_full_prompts_and_status(
    client: AsyncClient,
    db_session: AsyncSession,
):
    user_id, token, _, _ = await register_user(client)
    task_id = await _create_task(client, token)
    run_id = UUID(await _create_run(client, token, task_id))
    seeded = await _seed_nodes(db_session, run_id)

    response = await client.get(
        f"/api/v1/runs/{run_id}/nodes",
        headers=auth_headers(token),
    )

    assert response.status_code == 200
    body = response.json()
    assert len(body) == 2

    inspect = body[0]
    assert inspect["id"] == str(seeded[0].id)
    assert inspect["run_id"] == str(run_id)
    assert inspect["node_key"] == "inspect-1"
    assert inspect["name"] == "Inspect auth module"
    assert inspect["node_type"] == "inspect"
    assert inspect["original_prompt"] == "Review auth files"
    assert inspect["optimized_prompt"] == "Inspect src/auth/*.py for OAuth patterns"
    assert inspect["target_files"] == ["src/auth/oauth.py"]
    assert inspect["model"] == "gpt-4.1"
    assert inspect["result_text"] == "Found OAuth stub"
    assert inspect["quality_score"] == pytest.approx(0.875)
    assert inspect["tokens_used"] == 420
    assert inspect["latency_ms"] == 1200
    assert inspect["status"] == "completed"
    assert inspect["exec_order"] == 1

    implement = body[1]
    assert implement["node_key"] == "implement-1"
    assert implement["node_type"] == "implement"
    assert implement["status"] == "pending"
    assert implement["exec_order"] == 2
    assert implement["target_files"] == ["src/auth/oauth.py", "src/routes/login.py"]


@pytest.mark.asyncio
async def test_list_prompt_run_nodes_returns_empty_list_when_no_nodes(client: AsyncClient):
    _, token, _, _ = await register_user(client)
    task_id = await _create_task(client, token)
    run_id = await _create_run(client, token, task_id)

    response = await client.get(
        f"/api/v1/runs/{run_id}/nodes",
        headers=auth_headers(token),
    )

    assert response.status_code == 200
    assert response.json() == []


@pytest.mark.asyncio
async def test_list_prompt_run_nodes_returns_404_for_foreign_run(
    client: AsyncClient,
    db_session: AsyncSession,
):
    owner_id, _, _, _ = await register_user(client)
    _, other_token, _, _ = await register_user(client)

    task = await TaskRepository(db_session).create(
        user_id=UUID(owner_id),
        raw_input="Private task",
    )
    run = await PromptRunRepository(db_session).create(
        user_id=UUID(owner_id),
        task_id=task.id,
    )

    response = await client.get(
        f"/api/v1/runs/{run.id}/nodes",
        headers=auth_headers(other_token),
    )

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_list_prompt_run_nodes_requires_auth(client: AsyncClient):
    _, token, _, _ = await register_user(client)
    task_id = await _create_task(client, token)
    run_id = await _create_run(client, token, task_id)

    response = await client.get(f"/api/v1/runs/{run_id}/nodes")

    assert response.status_code == 401
