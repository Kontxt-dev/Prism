from httpx import AsyncClient

from tests.conftest import auth_headers, register_user, register_user_with_api_key


async def test_get_preferences_auto_creates_defaults(client: AsyncClient):
    user_id, token, _, _ = await register_user(client)

    response = await client.get(
        "/api/v1/users/me/preferences",
        headers=auth_headers(token),
    )

    assert response.status_code == 200
    body = response.json()
    assert body["user_id"] == user_id
    assert body["output_style"] == "balanced"
    assert body["expertise_level"] == "intermediate"
    assert body["default_mode"] == "companion"
    assert body["default_approval_mode"] == "step"
    assert body["domain_tags"] == []
    assert body["change_budget"] == {
        "max_files_to_edit": 3,
        "max_new_files": 0,
        "refactor_level": "none",
        "must_follow_existing": True,
        "architecture_changes": False,
    }


async def test_get_preferences_returns_401_without_auth(client: AsyncClient):
    response = await client.get("/api/v1/users/me/preferences")

    assert response.status_code == 401
    assert response.json()["error"] == "unauthorized"


async def test_patch_preferences_updates_fields(client: AsyncClient):
    _, token, _, _ = await register_user(client)

    patch = await client.patch(
        "/api/v1/users/me/preferences",
        headers=auth_headers(token),
        json={
            "output_style": "concise",
            "default_mode": "indexed",
            "default_approval_mode": "auto",
            "domain_tags": ["typescript", "react"],
            "constraints": "Prefer functional components.",
            "change_budget": {
                "max_files_to_edit": 2,
                "max_new_files": 1,
                "refactor_level": "light",
                "must_follow_existing": True,
                "architecture_changes": False,
            },
        },
    )

    assert patch.status_code == 200
    body = patch.json()
    assert body["output_style"] == "concise"
    assert body["default_mode"] == "indexed"
    assert body["default_approval_mode"] == "auto"
    assert body["domain_tags"] == ["typescript", "react"]
    assert body["constraints"] == "Prefer functional components."
    assert body["change_budget"]["max_files_to_edit"] == 2

    get_response = await client.get(
        "/api/v1/users/me/preferences",
        headers=auth_headers(token),
    )
    assert get_response.status_code == 200
    assert get_response.json()["output_style"] == "concise"


async def test_patch_preferences_rejects_invalid_enum(client: AsyncClient):
    _, token, _, _ = await register_user(client)

    response = await client.patch(
        "/api/v1/users/me/preferences",
        headers=auth_headers(token),
        json={"output_style": "verbose"},
    )

    assert response.status_code == 422


async def test_preferences_work_with_api_key_auth(client: AsyncClient):
    _, api_key, _ = await register_user_with_api_key(client)

    response = await client.get(
        "/api/v1/users/me/preferences",
        headers={"Authorization": f"Bearer {api_key}"},
    )

    assert response.status_code == 200
    assert response.json()["default_mode"] == "companion"
