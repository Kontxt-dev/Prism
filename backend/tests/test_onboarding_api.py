import pytest
from httpx import AsyncClient

from tests.conftest import auth_headers, register_user


@pytest.mark.asyncio
async def test_apply_onboarding_maps_answers_to_preferences(client: AsyncClient):
    _, token, _, _ = await register_user(client)

    response = await client.post(
        "/api/v1/users/me/onboarding",
        headers=auth_headers(token),
        json={
            "task_type": "feature",
            "existing_code": "cursor",
            "carefulness": "minimal",
            "project_connection": "skip",
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["preferences"]["default_mode"] == "companion"
    assert body["preferences"]["default_approval_mode"] == "step"
    assert body["preferences"]["output_style"] == "balanced"
    assert body["preferences"]["domain_tags"] == ["feature"]
    assert body["scope_policy"]["mode"] == "companion"
    assert body["scope_policy"]["output_format"] == "cursor_scoped"
    assert body["scope_policy"]["change_budget"]["max_files_to_edit"] == 3


@pytest.mark.asyncio
async def test_apply_onboarding_greenfield_without_existing_code(client: AsyncClient):
    _, token, _, _ = await register_user(client)

    response = await client.post(
        "/api/v1/users/me/onboarding",
        headers=auth_headers(token),
        json={
            "task_type": "greenfield",
            "existing_code": "none",
            "carefulness": "normal",
            "project_connection": "skip",
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["preferences"]["default_mode"] == "greenfield"
    assert body["scope_policy"]["mode"] == "greenfield"
    assert body["scope_policy"]["output_format"] == "full_execution"


@pytest.mark.asyncio
async def test_apply_onboarding_persists_to_preferences_get(client: AsyncClient):
    _, token, _, _ = await register_user(client)

    await client.post(
        "/api/v1/users/me/onboarding",
        headers=auth_headers(token),
        json={
            "task_type": "fix",
            "existing_code": "cursor",
            "carefulness": "normal",
            "project_connection": "bridge",
        },
    )

    prefs = await client.get(
        "/api/v1/users/me/preferences",
        headers=auth_headers(token),
    )
    assert prefs.status_code == 200
    body = prefs.json()
    assert body["default_mode"] == "indexed"
    assert body["output_style"] == "concise"
    assert body["change_budget"]["max_files_to_edit"] == 2


@pytest.mark.asyncio
async def test_apply_onboarding_requires_auth(client: AsyncClient):
    response = await client.post(
        "/api/v1/users/me/onboarding",
        json={
            "task_type": "feature",
            "existing_code": "cursor",
            "carefulness": "minimal",
        },
    )

    assert response.status_code == 401
