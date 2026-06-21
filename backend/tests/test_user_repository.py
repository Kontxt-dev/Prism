from uuid import UUID

import pytest

from app.core.security import hash_password
from app.repositories.user_repository import UserRepository


@pytest.mark.asyncio
async def test_create_account_persists_user(db_session):
    repo = UserRepository(db_session)
    user = await repo.create_account(
        email="repo-test@example.com",
        password_hash=hash_password("securepass123"),
        full_name="Repo Test",
        company="Acme",
        job_title="Engineer",
        terms_version="2025-06-21",
    )

    assert isinstance(user.id, UUID)
    assert user.email == "repo-test@example.com"
    assert user.full_name == "Repo Test"
    assert user.is_active is True
    assert user.password_hash is not None
    assert user.api_key_hash is None
    assert user.api_key_prefix is None
    assert user.terms_version == "2025-06-21"


@pytest.mark.asyncio
async def test_get_by_email_returns_user(db_session):
    repo = UserRepository(db_session)
    created = await repo.create_account(
        email="lookup@example.com",
        password_hash=hash_password("securepass123"),
        full_name="Lookup User",
        company=None,
        job_title=None,
        terms_version="2025-06-21",
    )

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
    created = await repo.create_account(
        email="apikey@example.com",
        password_hash=hash_password("securepass123"),
        full_name="API User",
        company=None,
        job_title=None,
        terms_version="2025-06-21",
    )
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
    created = await repo.create_account(
        email="prefix@example.com",
        password_hash=hash_password("securepass123"),
        full_name="Prefix User",
        company=None,
        job_title=None,
        terms_version="2025-06-21",
    )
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
