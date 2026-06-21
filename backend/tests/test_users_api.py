from uuid import uuid4

import pytest
from httpx import AsyncClient

from app.config import settings
from tests.conftest import auth_headers, register_payload, register_user, register_user_with_api_key


@pytest.mark.asyncio
async def test_register_user_returns_201(client: AsyncClient):
    payload = register_payload(f"register-{uuid4()}@example.com")

    response = await client.post("/api/v1/auth/register", json=payload)

    assert response.status_code == 201
    body = response.json()
    assert body["access_token"]
    assert body["refresh_token"]
    assert body["expires_in"] > 0
    assert body["user"]["email"] == payload["email"]
    assert body["user"]["full_name"] == payload["full_name"]
    assert body["user"]["is_active"] is True
    assert body["user"]["terms_version"] == settings.terms_version


@pytest.mark.asyncio
async def test_register_user_rejects_duplicate_email(client: AsyncClient):
    email = f"dup-{uuid4()}@example.com"
    first = await client.post("/api/v1/auth/register", json=register_payload(email))
    assert first.status_code == 201

    second = await client.post("/api/v1/auth/register", json=register_payload(email))

    assert second.status_code == 409
    body = second.json()
    assert body["error"] == "conflict"
    assert "correlation_id" in body


@pytest.mark.asyncio
async def test_register_user_normalizes_email(client: AsyncClient):
    local = f"normalize-{uuid4()}"
    email = f"{local}@example.com"
    payload = register_payload(f"  {local.upper()}@EXAMPLE.com  ")

    response = await client.post("/api/v1/auth/register", json=payload)

    assert response.status_code == 201
    assert response.json()["user"]["email"] == email


@pytest.mark.asyncio
async def test_register_user_rejects_invalid_email(client: AsyncClient):
    payload = register_payload("not-an-email")
    response = await client.post("/api/v1/auth/register", json=payload)

    assert response.status_code == 422


@pytest.mark.asyncio
async def test_register_user_rejects_without_terms(client: AsyncClient):
    payload = register_payload(f"no-terms-{uuid4()}@example.com")
    payload["terms_accepted"] = False

    response = await client.post("/api/v1/auth/register", json=payload)

    assert response.status_code == 422


@pytest.mark.asyncio
async def test_get_user_returns_profile(client: AsyncClient):
    user_id, token, _, email = await register_user(client)

    response = await client.get(f"/api/v1/users/{user_id}", headers=auth_headers(token))

    assert response.status_code == 200
    assert response.json()["email"] == email


@pytest.mark.asyncio
async def test_get_user_returns_403_for_other_user(client: AsyncClient):
    _, token, _, _ = await register_user(client)

    response = await client.get(f"/api/v1/users/{uuid4()}", headers=auth_headers(token))

    assert response.status_code == 403
    assert response.json()["error"] == "forbidden"


@pytest.mark.asyncio
async def test_register_stores_password_hash_not_plaintext(client: AsyncClient, db_session):
    from uuid import UUID

    from sqlalchemy import select

    from app.db.models.user import User

    payload = register_payload(f"stored-{uuid4()}@example.com")
    created = await client.post("/api/v1/auth/register", json=payload)
    user_id = created.json()["user"]["id"]

    result = await db_session.execute(select(User).where(User.id == UUID(user_id)))
    user = result.scalar_one()

    assert user.password_hash is not None
    assert user.password_hash != payload["password"]


@pytest.mark.asyncio
async def test_issue_api_key_rejects_duplicate_issue(client: AsyncClient):
    user_id, token, _, _ = await register_user(client)

    first = await client.post(
        f"/api/v1/users/{user_id}/api-key",
        headers=auth_headers(token),
    )
    assert first.status_code == 201

    second = await client.post(
        f"/api/v1/users/{user_id}/api-key",
        headers=auth_headers(token),
    )

    assert second.status_code == 409
    assert second.json()["error"] == "conflict"


@pytest.mark.asyncio
async def test_issue_api_key_requires_authentication(client: AsyncClient):
    user_id, _, _, _ = await register_user(client)

    response = await client.post(f"/api/v1/users/{user_id}/api-key")

    assert response.status_code == 401
    assert response.json()["error"] == "unauthorized"


@pytest.mark.asyncio
async def test_get_user_does_not_expose_secrets(client: AsyncClient):
    user_id, token, _, _ = await register_user(client)

    response = await client.get(f"/api/v1/users/{user_id}", headers=auth_headers(token))

    assert response.status_code == 200
    body = response.json()
    assert "password" not in body
    assert "password_hash" not in body
    assert "api_key" not in body


@pytest.mark.asyncio
async def test_api_key_auth_still_works_for_programmatic_access(client: AsyncClient):
    user_id, api_key, email = await register_user_with_api_key(client)

    response = await client.get("/api/v1/users/me", headers=auth_headers(api_key))

    assert response.status_code == 200
    assert response.json()["email"] == email
    assert response.json()["id"] == user_id
