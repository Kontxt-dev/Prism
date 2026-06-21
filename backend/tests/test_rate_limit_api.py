from collections.abc import AsyncGenerator
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_db
from app.config import settings
from app.main import create_app
from app.services.rate_limit_service import refresh_rate_limit_policies
from tests.conftest import auth_headers, register_payload, register_user_with_api_key


@pytest.fixture
async def rate_limited_client(db_session: AsyncSession, monkeypatch) -> AsyncGenerator[AsyncClient, None]:
    monkeypatch.setattr(settings, "rate_limit_register_max", 2)
    monkeypatch.setattr(settings, "rate_limit_register_window_sec", 3600)
    monkeypatch.setattr(settings, "rate_limit_auth_read_max", 3)
    monkeypatch.setattr(settings, "rate_limit_auth_read_window_sec", 60)
    monkeypatch.setattr(settings, "rate_limit_auth_write_max", 10)
    monkeypatch.setattr(settings, "rate_limit_auth_write_window_sec", 3600)
    refresh_rate_limit_policies()

    app = create_app(testing=True, rate_limit_enabled=True)

    async def override_get_db() -> AsyncGenerator[AsyncSession, None]:
        yield db_session

    app.dependency_overrides[get_db] = override_get_db

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
        yield ac

    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_register_returns_429_after_limit_exceeded(rate_limited_client: AsyncClient):
    first = await rate_limited_client.post(
        "/api/v1/auth/register",
        json=register_payload(f"rl-1-{uuid4()}@example.com"),
    )
    second = await rate_limited_client.post(
        "/api/v1/auth/register",
        json=register_payload(f"rl-2-{uuid4()}@example.com"),
    )
    third = await rate_limited_client.post(
        "/api/v1/auth/register",
        json=register_payload(f"rl-3-{uuid4()}@example.com"),
    )

    assert first.status_code == 201
    assert second.status_code == 201
    assert third.status_code == 429
    body = third.json()
    assert body["error"] == "rate_limit_exceeded"
    assert "correlation_id" in body
    assert third.headers.get("Retry-After") is not None


@pytest.mark.asyncio
async def test_auth_read_returns_429_after_limit_exceeded(rate_limited_client: AsyncClient):
    _, api_key, _ = await register_user_with_api_key(rate_limited_client)

    for _ in range(3):
        response = await rate_limited_client.get(
            "/api/v1/users/me",
            headers=auth_headers(api_key),
        )
        assert response.status_code == 200

    blocked = await rate_limited_client.get(
        "/api/v1/users/me",
        headers=auth_headers(api_key),
    )

    assert blocked.status_code == 429
    assert blocked.json()["error"] == "rate_limit_exceeded"


@pytest.mark.asyncio
async def test_rate_limits_are_isolated_per_api_key(rate_limited_client: AsyncClient):
    _, api_key_a, _ = await register_user_with_api_key(rate_limited_client)

    for _ in range(3):
        await rate_limited_client.get("/api/v1/users/me", headers=auth_headers(api_key_a))

    blocked_a = await rate_limited_client.get("/api/v1/users/me", headers=auth_headers(api_key_a))
    assert blocked_a.status_code == 429

    _, api_key_b, _ = await register_user_with_api_key(rate_limited_client)
    allowed_b = await rate_limited_client.get("/api/v1/users/me", headers=auth_headers(api_key_b))
    assert allowed_b.status_code == 200
