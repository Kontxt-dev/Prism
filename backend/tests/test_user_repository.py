from uuid import UUID

import pytest

from app.repositories.user_repository import UserRepository


@pytest.mark.asyncio
async def test_create_persists_user(db_session):
    repo = UserRepository(db_session)
    user = await repo.create("repo-test@example.com")

    assert isinstance(user.id, UUID)
    assert user.email == "repo-test@example.com"
    assert user.is_active is True
    assert user.api_key_hash is None
    assert user.api_key_prefix is None


@pytest.mark.asyncio
async def test_get_by_email_returns_user(db_session):
    repo = UserRepository(db_session)
    created = await repo.create("lookup@example.com")

    found = await repo.get_by_email("lookup@example.com")

    assert found is not None
    assert found.id == created.id


@pytest.mark.asyncio
async def test_get_by_email_returns_none_when_missing(db_session):
    repo = UserRepository(db_session)

    found = await repo.get_by_email("missing@example.com")

    assert found is None
