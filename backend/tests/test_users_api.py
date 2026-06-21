from uuid import uuid4

import pytest
from httpx import AsyncClient

from tests.conftest import auth_headers, register_user_with_api_key


@pytest.mark.asyncio
async def test_register_user_returns_201(client: AsyncClient):
    email = f"register-{uuid4()}@example.com"

    response = await client.post("/api/v1/users/register", json={"email": email})

    assert response.status_code == 201
    body = response.json()
    assert body["email"] == email
    assert body["is_active"] is True
    assert "id" in body
    assert "created_at" in body


@pytest.mark.asyncio
async def test_register_user_rejects_duplicate_email(client: AsyncClient):
    email = f"dup-{uuid4()}@example.com"
    first = await client.post("/api/v1/users/register", json={"email": email})
    assert first.status_code == 201

    second = await client.post("/api/v1/users/register", json={"email": email})

    assert second.status_code == 409
    body = second.json()
    assert body["error"] == "conflict"
    assert "correlation_id" in body


@pytest.mark.asyncio
async def test_register_user_normalizes_email(client: AsyncClient):
    local = f"normalize-{uuid4()}"
    email = f"{local}@example.com"

    response = await client.post(
        "/api/v1/users/register",
        json={"email": f"  {local.upper()}@EXAMPLE.com  "},
    )

    assert response.status_code == 201
    assert response.json()["email"] == email


@pytest.mark.asyncio
async def test_register_user_rejects_invalid_email(client: AsyncClient):
    response = await client.post("/api/v1/users/register", json={"email": "not-an-email"})

    assert response.status_code == 422


@pytest.mark.asyncio
async def test_get_user_returns_profile(client: AsyncClient):
    user_id, api_key, email = await register_user_with_api_key(client)

    response = await client.get(f"/api/v1/users/{user_id}", headers=auth_headers(api_key))

    assert response.status_code == 200
    assert response.json()["email"] == email


@pytest.mark.asyncio
async def test_get_user_returns_404_for_unknown_id(client: AsyncClient):
    _, api_key, _ = await register_user_with_api_key(client)

    response = await client.get(f"/api/v1/users/{uuid4()}", headers=auth_headers(api_key))

    assert response.status_code == 404
    body = response.json()
    assert body["error"] == "not_found"
    assert "correlation_id" in body


@pytest.mark.asyncio
async def test_issue_api_key_returns_201(client: AsyncClient):
    email = f"apikey-{uuid4()}@example.com"
    created = await client.post("/api/v1/users/register", json={"email": email})
    user_id = created.json()["id"]

    response = await client.post(f"/api/v1/users/{user_id}/api-key")

    assert response.status_code == 201
    body = response.json()
    assert body["user_id"] == user_id
    assert body["api_key"].startswith("prism_sk_")
    assert body["api_key_prefix"] == body["api_key"][:12]
    assert "message" in body


@pytest.mark.asyncio
async def test_issue_api_key_stores_hash_not_plaintext(client: AsyncClient, db_session):
    from uuid import UUID

    from sqlalchemy import select

    from app.db.models.user import User

    email = f"stored-{uuid4()}@example.com"
    created = await client.post("/api/v1/users/register", json={"email": email})
    user_id = created.json()["id"]

    response = await client.post(f"/api/v1/users/{user_id}/api-key")
    api_key = response.json()["api_key"]

    result = await db_session.execute(select(User).where(User.id == UUID(user_id)))
    user = result.scalar_one()

    assert user.api_key_hash is not None
    assert user.api_key_hash != api_key
    assert user.api_key_prefix == api_key[:12]


@pytest.mark.asyncio
async def test_issue_api_key_rejects_duplicate_issue(client: AsyncClient):
    email = f"dup-key-{uuid4()}@example.com"
    created = await client.post("/api/v1/users/register", json={"email": email})
    user_id = created.json()["id"]
    first = await client.post(f"/api/v1/users/{user_id}/api-key")
    assert first.status_code == 201

    second = await client.post(f"/api/v1/users/{user_id}/api-key")

    assert second.status_code == 409
    assert second.json()["error"] == "conflict"


@pytest.mark.asyncio
async def test_issue_api_key_returns_404_for_unknown_user(client: AsyncClient):
    response = await client.post(f"/api/v1/users/{uuid4()}/api-key")

    assert response.status_code == 404
    assert response.json()["error"] == "not_found"


@pytest.mark.asyncio
async def test_get_user_does_not_expose_api_key_fields(client: AsyncClient):
    user_id, api_key, _ = await register_user_with_api_key(
        client,
        email=f"private-{uuid4()}@example.com",
    )

    response = await client.get(f"/api/v1/users/{user_id}", headers=auth_headers(api_key))

    assert response.status_code == 200
    body = response.json()
    assert "api_key" not in body
    assert "api_key_hash" not in body
    assert "api_key_prefix" not in body
