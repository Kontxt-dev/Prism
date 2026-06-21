from uuid import uuid4

import pytest
from httpx import AsyncClient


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
    email = f"get-{uuid4()}@example.com"
    created = await client.post("/api/v1/users/register", json={"email": email})
    user_id = created.json()["id"]

    response = await client.get(f"/api/v1/users/{user_id}")

    assert response.status_code == 200
    assert response.json()["email"] == email


@pytest.mark.asyncio
async def test_get_user_returns_404_for_unknown_id(client: AsyncClient):
    response = await client.get(f"/api/v1/users/{uuid4()}")

    assert response.status_code == 404
    body = response.json()
    assert body["error"] == "not_found"
    assert "correlation_id" in body
