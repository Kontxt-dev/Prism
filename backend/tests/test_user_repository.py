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


@pytest.mark.asyncio
async def test_set_api_key_persists_hash_and_prefix(db_session):
    from app.core.security import extract_stored_prefix, generate_api_key, hash_api_key

    repo = UserRepository(db_session)
    created = await repo.create("apikey@example.com")
    api_key = generate_api_key()

    updated = await repo.set_api_key(
        created.id,
        api_key_hash=hash_api_key(api_key),
        api_key_prefix=extract_stored_prefix(api_key),
    )

    assert updated.api_key_hash is not None
    assert updated.api_key_hash != api_key
    assert updated.api_key_prefix == api_key[:12]


@pytest.mark.asyncio
async def test_get_by_api_key_prefix_returns_user(db_session):
    from app.core.security import extract_stored_prefix, generate_api_key, hash_api_key

    repo = UserRepository(db_session)
    created = await repo.create("prefix@example.com")
    api_key = generate_api_key()
    prefix = extract_stored_prefix(api_key)
    await repo.set_api_key(
        created.id,
        api_key_hash=hash_api_key(api_key),
        api_key_prefix=prefix,
    )

    found = await repo.get_by_api_key_prefix(prefix)

    assert found is not None
    assert found.id == created.id
