from uuid import uuid4

import pytest
from httpx import AsyncClient

from tests.conftest import auth_headers, register_user_with_api_key


@pytest.mark.asyncio
async def test_get_current_user_profile_returns_200(client: AsyncClient):
    user_id, api_key, email = await register_user_with_api_key(client)

    response = await client.get("/api/v1/users/me", headers=auth_headers(api_key))

    assert response.status_code == 200
    body = response.json()
    assert body["id"] == user_id
    assert body["email"] == email


@pytest.mark.asyncio
async def test_get_current_user_profile_returns_401_without_header(client: AsyncClient):
    response = await client.get("/api/v1/users/me")

    assert response.status_code == 401
    body = response.json()
    assert body["error"] == "unauthorized"
    assert "correlation_id" in body


@pytest.mark.asyncio
async def test_get_current_user_profile_returns_401_with_invalid_key(client: AsyncClient):
    response = await client.get(
        "/api/v1/users/me",
        headers=auth_headers("prism_sk_invalid-key-value"),
    )

    assert response.status_code == 401
    assert response.json()["error"] == "unauthorized"


@pytest.mark.asyncio
async def test_get_current_user_profile_returns_401_with_malformed_header(client: AsyncClient):
    response = await client.get(
        "/api/v1/users/me",
        headers={"Authorization": "Token not-a-bearer-key"},
    )

    assert response.status_code == 401
    assert response.json()["error"] == "unauthorized"


@pytest.mark.asyncio
async def test_get_user_requires_authentication(client: AsyncClient):
    user_id, _, _ = await register_user_with_api_key(client)

    response = await client.get(f"/api/v1/users/{user_id}")

    assert response.status_code == 401
    assert response.json()["error"] == "unauthorized"


@pytest.mark.asyncio
async def test_get_user_returns_403_for_inactive_account(client: AsyncClient, db_session):
    from uuid import UUID

    from sqlalchemy import select

    from app.db.models.user import User

    user_id, api_key, _ = await register_user_with_api_key(client)

    result = await db_session.execute(select(User).where(User.id == UUID(user_id)))
    user = result.scalar_one()
    user.is_active = False
    await db_session.flush()

    response = await client.get("/api/v1/users/me", headers=auth_headers(api_key))

    assert response.status_code == 403
    assert response.json()["error"] == "forbidden"


@pytest.mark.asyncio
async def test_register_returns_api_key_for_immediate_auth(client: AsyncClient):
    email = f"bootstrap-{uuid4()}@example.com"

    response = await client.post("/api/v1/users/register", json={"email": email})

    assert response.status_code == 201
    body = response.json()
    assert body["api_key"].startswith("prism_sk_")

    me = await client.get("/api/v1/users/me", headers=auth_headers(body["api_key"]))
    assert me.status_code == 200
    assert me.json()["email"] == email
