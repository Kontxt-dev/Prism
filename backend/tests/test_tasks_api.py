from datetime import UTC, datetime
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import TaskStatus
from app.core.exceptions import NotFoundError
from app.db.models.task import Task
from app.repositories.project_repository import ProjectRepository
from app.repositories.task_repository import TaskRepository
from app.schemas.task import TaskCreateRequest
from app.services.task_service import TaskService
from tests.conftest import auth_headers, register_user, register_user_with_api_key


@pytest.fixture
def task_repository() -> AsyncMock:
    repo = AsyncMock()
    repo.session.refresh = AsyncMock()
    return repo


@pytest.fixture
def project_repository() -> AsyncMock:
    return AsyncMock()


@pytest.fixture
def task_service(task_repository: AsyncMock, project_repository: AsyncMock) -> TaskService:
    return TaskService(task_repository, project_repository)


@pytest.mark.asyncio
async def test_create_task_persists_without_project(
    task_service: TaskService,
    task_repository: AsyncMock,
    project_repository: AsyncMock,
):
    user_id = uuid4()
    body = TaskCreateRequest(raw_input="Add refresh token support to auth")
    now = datetime.now(UTC)

    async def capture_create(**kwargs) -> Task:
        return Task(
            id=uuid4(),
            user_id=kwargs["user_id"],
            raw_input=kwargs["raw_input"],
            project_id=kwargs.get("project_id"),
            status=TaskStatus.CREATED,
            created_at=now,
            updated_at=now,
        )

    task_repository.create.side_effect = capture_create

    result = await task_service.create_task(user_id, body)

    assert result.raw_input == "Add refresh token support to auth"
    assert result.status == TaskStatus.CREATED
    assert result.project_id is None
    task_repository.create.assert_awaited_once_with(
        user_id=user_id,
        raw_input="Add refresh token support to auth",
        project_id=None,
    )
    project_repository.get_by_id_for_user.assert_not_awaited()


@pytest.mark.asyncio
async def test_create_task_validates_project_ownership(
    task_service: TaskService,
    task_repository: AsyncMock,
    project_repository: AsyncMock,
):
    user_id = uuid4()
    project_id = uuid4()
    project_repository.get_by_id_for_user.return_value = None

    with pytest.raises(NotFoundError):
        await task_service.create_task(
            user_id,
            TaskCreateRequest(raw_input="Fix login bug", project_id=project_id),
        )

    task_repository.create.assert_not_awaited()


@pytest.mark.asyncio
async def test_create_task_api_returns_201(client: AsyncClient):
    _, token, _, _ = await register_user(client)

    response = await client.post(
        "/api/v1/tasks",
        headers=auth_headers(token),
        json={"raw_input": "Add rate limiting to the login endpoint"},
    )

    assert response.status_code == 201
    body = response.json()
    assert body["raw_input"] == "Add rate limiting to the login endpoint"
    assert body["status"] == "created"
    assert body["project_id"] is None
    assert body["intent_json"] is None
    assert body["error_message"] is None
    assert "id" in body
    assert "created_at" in body


@pytest.mark.asyncio
async def test_create_task_api_with_project(client: AsyncClient, db_session: AsyncSession):
    from uuid import UUID

    user_id, token, _, _ = await register_user(client)
    project = await ProjectRepository(db_session).create(
        user_id=UUID(user_id),
        name="Auth Service",
        root_path="/tmp/auth-service",
    )

    response = await client.post(
        "/api/v1/tasks",
        headers=auth_headers(token),
        json={
            "raw_input": "Fix JWT expiry handling",
            "project_id": str(project.id),
        },
    )

    assert response.status_code == 201
    assert response.json()["project_id"] == str(project.id)


@pytest.mark.asyncio
async def test_create_task_api_rejects_foreign_project(client: AsyncClient, db_session: AsyncSession):
    from uuid import UUID

    owner_id, _, _, _ = await register_user(client)
    _, other_token, _, _ = await register_user(client)
    project = await ProjectRepository(db_session).create(
        user_id=UUID(owner_id),
        name="Private Repo",
        root_path="/tmp/private",
    )

    response = await client.post(
        "/api/v1/tasks",
        headers=auth_headers(other_token),
        json={
            "raw_input": "Should not link to someone else's project",
            "project_id": str(project.id),
        },
    )

    assert response.status_code == 404
    assert response.json()["error"] == "not_found"


@pytest.mark.asyncio
async def test_create_task_api_requires_auth(client: AsyncClient):
    response = await client.post(
        "/api/v1/tasks",
        json={"raw_input": "Unauthenticated task"},
    )

    assert response.status_code == 401


@pytest.mark.asyncio
async def test_create_task_api_rejects_empty_input(client: AsyncClient):
    _, token, _, _ = await register_user(client)

    response = await client.post(
        "/api/v1/tasks",
        headers=auth_headers(token),
        json={"raw_input": ""},
    )

    assert response.status_code == 422


@pytest.mark.asyncio
async def test_create_task_api_works_with_api_key(client: AsyncClient):
    _, api_key, _ = await register_user_with_api_key(client)

    response = await client.post(
        "/api/v1/tasks",
        headers=auth_headers(api_key),
        json={"raw_input": "Create task via API key"},
    )

    assert response.status_code == 201
    assert response.json()["raw_input"] == "Create task via API key"


@pytest.mark.asyncio
async def test_create_task_api_persists_row(client: AsyncClient, db_session: AsyncSession):
    from uuid import UUID

    user_id, token, _, _ = await register_user(client)

    created = await client.post(
        "/api/v1/tasks",
        headers=auth_headers(token),
        json={"raw_input": "Persisted task row"},
    )
    task_id = created.json()["id"]

    stored = await TaskRepository(db_session).get_by_id_for_user(UUID(task_id), UUID(user_id))
    assert stored is not None
    assert stored.raw_input == "Persisted task row"
    assert stored.status == TaskStatus.CREATED
