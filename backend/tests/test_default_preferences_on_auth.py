from uuid import UUID

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.user_preference_repository import UserPreferenceRepository
from tests.conftest import register_payload, register_user


def assert_default_policy(pref) -> None:
    assert pref.output_style == "balanced"
    assert pref.expertise_level == "intermediate"
    assert pref.default_mode == "companion"
    assert pref.default_approval_mode == "step"
    assert pref.domain_tags == []
    assert pref.change_budget_json == {
        "max_files_to_edit": 3,
        "max_new_files": 0,
        "refactor_level": "none",
        "must_follow_existing": True,
        "architecture_changes": False,
    }


@pytest.mark.asyncio
async def test_register_creates_default_preferences(
    client: AsyncClient,
    db_session: AsyncSession,
):
    user_id, _, _, _ = await register_user(client)

    repo = UserPreferenceRepository(db_session)
    pref = await repo.get_by_user_id(UUID(user_id))

    assert pref is not None
    assert_default_policy(pref)


@pytest.mark.asyncio
async def test_login_ensures_preferences_for_legacy_user(
    client: AsyncClient,
    db_session: AsyncSession,
):
    user_id, _, _, email = await register_user(client)

    repo = UserPreferenceRepository(db_session)
    existing = await repo.get_by_user_id(UUID(user_id))
    assert existing is not None
    await db_session.delete(existing)
    await db_session.flush()

    assert await repo.get_by_user_id(UUID(user_id)) is None

    login = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "securepass123"},
    )
    assert login.status_code == 200

    pref = await repo.get_by_user_id(UUID(user_id))
    assert pref is not None
    assert_default_policy(pref)


@pytest.mark.asyncio
async def test_login_does_not_reset_existing_preferences(
    client: AsyncClient,
    db_session: AsyncSession,
):
    user_id, token, _, email = await register_user(client)

    patch = await client.patch(
        "/api/v1/users/me/preferences",
        headers={"Authorization": f"Bearer {token}"},
        json={"output_style": "concise", "default_mode": "indexed"},
    )
    assert patch.status_code == 200

    login = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "securepass123"},
    )
    assert login.status_code == 200

    repo = UserPreferenceRepository(db_session)
    pref = await repo.get_by_user_id(UUID(user_id))
    assert pref is not None
    assert pref.output_style == "concise"
    assert pref.default_mode == "indexed"


@pytest.mark.asyncio
async def test_new_registration_has_preferences_before_first_preferences_get(
    client: AsyncClient,
    db_session: AsyncSession,
):
    payload = register_payload()
    response = await client.post("/api/v1/auth/register", json=payload)
    assert response.status_code == 201
    user_id = response.json()["user"]["id"]

    repo = UserPreferenceRepository(db_session)
    pref = await repo.get_by_user_id(UUID(user_id))
    assert pref is not None
    assert_default_policy(pref)
