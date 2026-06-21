from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.core.exceptions import ConflictError
from app.db.models.user import User
from app.services.user_service import UserService


@pytest.fixture
def user_repository() -> AsyncMock:
    return AsyncMock()


@pytest.fixture
def user_service(user_repository: AsyncMock) -> UserService:
    return UserService(user_repository)


@pytest.mark.asyncio
async def test_register_creates_user(user_service: UserService, user_repository: AsyncMock):
    user_repository.get_by_email.return_value = None
    created = User(email="dev@example.com", is_active=True)
    created.id = uuid4()
    user_repository.create.return_value = created

    result = await user_service.register("  Dev@Example.com  ")

    user_repository.get_by_email.assert_awaited_once_with("dev@example.com")
    user_repository.create.assert_awaited_once_with("dev@example.com")
    assert result.email == "dev@example.com"


@pytest.mark.asyncio
async def test_register_rejects_duplicate_email(
    user_service: UserService, user_repository: AsyncMock
):
    user_repository.get_by_email.return_value = User(email="dev@example.com", is_active=True)

    with pytest.raises(ConflictError, match="already exists"):
        await user_service.register("dev@example.com")

    user_repository.create.assert_not_awaited()


@pytest.mark.asyncio
async def test_get_by_id_returns_user(user_service: UserService, user_repository: AsyncMock):
    user_id = uuid4()
    user = User(email="dev@example.com", is_active=True)
    user.id = user_id
    user_repository.get_by_id.return_value = user

    result = await user_service.get_by_id(str(user_id))

    assert result is user
    user_repository.get_by_id.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_by_id_returns_none(user_service: UserService, user_repository: AsyncMock):
    user_repository.get_by_id.return_value = None

    result = await user_service.get_by_id(str(uuid4()))

    assert result is None
