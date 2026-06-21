from uuid import uuid4

import pytest
from httpx import AsyncClient

from tests.conftest import auth_headers, register_payload, register_user


@pytest.mark.asyncio
async def test_get_current_user_profile_returns_200(client: AsyncClient):
    user_id, token, _, email = await register_user(client)

    response = await client.get("/api/v1/users/me", headers=auth_headers(token))
    body = response.json()
    assert body["id"] == user_id
    assert body["email"] == email
    assert body["full_name"] == "Test User"


@pytest.mark.asyncio
async def test_get_current_user_profile_returns_401_without_header(client: AsyncClient):
    response = await client.get("/api/v1/users/me")

    assert response.status_code == 401
    body = response.json()
    assert body["error"] == "unauthorized"
    assert "correlation_id" in body


@pytest.mark.asyncio
async def test_get_current_user_profile_returns_401_with_invalid_token(client: AsyncClient):
    response = await client.get(
        "/api/v1/users/me",
        headers=auth_headers("not-a-valid-token"),
    )

    assert response.status_code == 401
    assert response.json()["error"] == "unauthorized"


@pytest.mark.asyncio
async def test_login_returns_access_token(client: AsyncClient):
    payload = register_payload(f"login-{uuid4()}@example.com")
    await client.post("/api/v1/auth/register", json=payload)

    response = await client.post(
        "/api/v1/auth/login",
        json={"email": payload["email"], "password": payload["password"]},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["access_token"]
    assert body["user"]["email"] == payload["email"]


@pytest.mark.asyncio
async def test_login_rejects_wrong_password(client: AsyncClient):
    payload = register_payload(f"wrong-pass-{uuid4()}@example.com")
    await client.post("/api/v1/auth/register", json=payload)

    response = await client.post(
        "/api/v1/auth/login",
        json={"email": payload["email"], "password": "wrong-password"},
    )

    assert response.status_code == 401


@pytest.mark.asyncio
async def test_get_user_requires_authentication(client: AsyncClient):
    user_id, _, _, _ = await register_user(client)

    response = await client.get(f"/api/v1/users/{user_id}")

    assert response.status_code == 401
    assert response.json()["error"] == "unauthorized"


@pytest.mark.asyncio
async def test_get_user_returns_403_for_inactive_account(client: AsyncClient, db_session):
    from uuid import UUID

    from sqlalchemy import select

    from app.db.models.user import User

    user_id, token, _, _ = await register_user(client)

    result = await db_session.execute(select(User).where(User.id == UUID(user_id)))
    user = result.scalar_one()
    user.is_active = False
    await db_session.flush()

    response = await client.get("/api/v1/users/me", headers=auth_headers(token))

    assert response.status_code == 403
    assert response.json()["error"] == "forbidden"
