from uuid import uuid4

import pytest
from httpx import AsyncClient

from tests.conftest import auth_headers, register_payload, register_user


@pytest.mark.asyncio
async def test_register_returns_session_tokens(client: AsyncClient):
    payload = register_payload(f"session-{uuid4()}@example.com")
    response = await client.post("/api/v1/auth/register", json=payload)

    assert response.status_code == 201
    body = response.json()
    assert body["access_token"]
    assert body["refresh_token"]
    assert body["expires_in"] > 0
    assert body["refresh_expires_at"]


@pytest.mark.asyncio
async def test_refresh_rotates_tokens(client: AsyncClient):
    payload = register_payload(f"refresh-{uuid4()}@example.com")
    created = await client.post("/api/v1/auth/register", json=payload)
    body = created.json()
    old_refresh = body["refresh_token"]

    refreshed = await client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": old_refresh},
    )

    assert refreshed.status_code == 200
    new_body = refreshed.json()
    assert new_body["access_token"] != body["access_token"]
    assert new_body["refresh_token"] != old_refresh

    stale = await client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": old_refresh},
    )
    assert stale.status_code == 401


@pytest.mark.asyncio
async def test_logout_revokes_session(client: AsyncClient):
    _, access_token, refresh_token, _ = await register_user(client)

    logout = await client.post(
        "/api/v1/auth/logout",
        headers=auth_headers(access_token),
        json={"refresh_token": refresh_token},
    )
    assert logout.status_code == 204

    profile = await client.get("/api/v1/users/me", headers=auth_headers(access_token))
    assert profile.status_code == 401


@pytest.mark.asyncio
async def test_get_session_info(client: AsyncClient):
    _, access_token, _, _ = await register_user(client)

    response = await client.get(
        "/api/v1/auth/session",
        headers=auth_headers(access_token),
    )

    assert response.status_code == 200
    body = response.json()
    assert body["session_id"]
    assert body["expires_in"] >= 0
    assert body["refresh_expires_at"]
