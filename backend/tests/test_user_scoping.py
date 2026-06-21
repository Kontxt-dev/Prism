from uuid import uuid4

import pytest

from app.core.security import hash_password
from app.repositories.project_repository import ProjectRepository
from app.repositories.prompt_run_repository import PromptRunRepository
from app.repositories.task_repository import TaskRepository
from app.repositories.user_repository import UserRepository


async def _create_user(repo: UserRepository, email: str):
    return await repo.create_account(
        email=email,
        password_hash=hash_password("securepass123"),
        full_name="Test User",
        company=None,
        job_title=None,
        terms_version="2025-06-21",
    )


@pytest.mark.asyncio
async def test_task_repository_scopes_get_by_id_for_user(db_session):
    users = UserRepository(db_session)
    tasks = TaskRepository(db_session)

    owner = await _create_user(users, f"owner-{uuid4()}@example.com")
    other = await _create_user(users, f"other-{uuid4()}@example.com")
    task = await tasks.create(user_id=owner.id, raw_input="Add auth middleware")

    found = await tasks.get_by_id_for_user(task.id, owner.id)
    missing = await tasks.get_by_id_for_user(task.id, other.id)

    assert found is not None
    assert found.id == task.id
    assert missing is None


@pytest.mark.asyncio
async def test_task_repository_lists_only_owned_tasks(db_session):
    users = UserRepository(db_session)
    tasks = TaskRepository(db_session)

    owner = await _create_user(users, f"owner-{uuid4()}@example.com")
    other = await _create_user(users, f"other-{uuid4()}@example.com")
    await tasks.create(user_id=owner.id, raw_input="Task A")
    await tasks.create(user_id=other.id, raw_input="Task B")

    owner_tasks = await tasks.list_for_user(owner.id)
    other_tasks = await tasks.list_for_user(other.id)

    assert len(owner_tasks) == 1
    assert owner_tasks[0].raw_input == "Task A"
    assert len(other_tasks) == 1
    assert other_tasks[0].raw_input == "Task B"


@pytest.mark.asyncio
async def test_project_repository_scopes_by_user(db_session):
    users = UserRepository(db_session)
    projects = ProjectRepository(db_session)

    owner = await _create_user(users, f"owner-{uuid4()}@example.com")
    other = await _create_user(users, f"other-{uuid4()}@example.com")
    project = await projects.create(
        user_id=owner.id,
        name="Prism",
        root_path="/workspace/prism",
    )

    assert await projects.get_by_id_for_user(project.id, owner.id) is not None
    assert await projects.get_by_id_for_user(project.id, other.id) is None


@pytest.mark.asyncio
async def test_prompt_run_repository_scopes_by_user(db_session):
    users = UserRepository(db_session)
    tasks = TaskRepository(db_session)
    runs = PromptRunRepository(db_session)

    owner = await _create_user(users, f"owner-{uuid4()}@example.com")
    other = await _create_user(users, f"other-{uuid4()}@example.com")
    task = await tasks.create(user_id=owner.id, raw_input="Run pipeline")
    run = await runs.create(user_id=owner.id, task_id=task.id)

    assert await runs.get_by_id_for_user(run.id, owner.id) is not None
    assert await runs.get_by_id_for_user(run.id, other.id) is None
