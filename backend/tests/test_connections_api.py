from uuid import uuid4

import pytest
from httpx import AsyncClient

from tests.conftest import auth_headers, register_user


@pytest.mark.asyncio
async def test_list_connections_returns_catalog(client: AsyncClient):
    _, token, _, _ = await register_user(client)

    response = await client.get("/api/v1/connections", headers=auth_headers(token))

    assert response.status_code == 200
    body = response.json()
    assert body["connected_count"] == 0
    slugs = [item["connector"]["slug"] for item in body["connectors"]]
    assert "cursor" in slugs
    assert "slack" in slugs
    cursor = next(item for item in body["connectors"] if item["connector"]["slug"] == "cursor")
    assert cursor["connector"]["availability"] == "available"
    assert cursor["connection"] is None


@pytest.mark.asyncio
async def test_start_cursor_pair_returns_connect_urls(client: AsyncClient):
    _, token, _, _ = await register_user(client)

    response = await client.post(
        "/api/v1/connections/cursor/pair",
        headers=auth_headers(token),
    )

    assert response.status_code == 200
    body = response.json()
    assert len(body["pairing_code"]) == 9
    assert "-" in body["pairing_code"]
    assert body["expires_in_seconds"] == 900
    assert body["local_pair_url"].startswith("http://127.0.0.1:3737/pair")
    assert body["deep_link_url"].startswith("prism-bridge://pair")
    assert "/connections/bridge/download" in body["download_url"]
    assert "/connections/bridge/bootstrap.bat" in body["bootstrap_bat_url"]
    assert "/connections/bridge/bootstrap.sh" in body["bootstrap_sh_url"]


@pytest.mark.asyncio
async def test_bridge_manage_bat_endpoint(client: AsyncClient):
    response = await client.get(
        "/api/v1/connections/bridge/manage.bat",
        params={"api": "http://localhost:8000"},
    )
    assert response.status_code == 200
    assert "Prism Bridge Manager" in response.text
    assert "prism-bridge.exe" in response.text
    assert "disconnect" in response.text.lower() or "manage" in response.text.lower()


@pytest.mark.asyncio
async def test_pair_exchange_returns_device_token(client: AsyncClient):
    _, token, _, _ = await register_user(client)

    started = await client.post(
        "/api/v1/connections/cursor/pair",
        headers=auth_headers(token),
    )
    code = started.json()["pairing_code"]

    exchanged = await client.post(
        "/api/v1/connections/pair/exchange",
        json={
            "pairing_code": code,
            "device_name": "Test Machine",
            "connector_slug": "cursor",
        },
    )
    assert exchanged.status_code == 200
    body = exchanged.json()
    assert body["device_token"].startswith("prism_dev_")
    assert "mcpServers" in body["mcp_config"]

    # Idempotent retry returns the same token while the session is still valid
    again = await client.post(
        "/api/v1/connections/pair/exchange",
        json={
            "pairing_code": code,
            "device_name": "Other",
            "connector_slug": "cursor",
        },
    )
    assert again.status_code == 200
    assert again.json()["device_token"] == body["device_token"]


@pytest.mark.asyncio
async def test_start_cursor_connection_returns_pairing_token(client: AsyncClient):
    _, token, _, _ = await register_user(client)

    response = await client.post(
        "/api/v1/connections/cursor/connect",
        headers=auth_headers(token),
    )

    assert response.status_code == 200
    body = response.json()
    assert body["connector_slug"] == "cursor"
    assert body["status"] == "pending"
    assert body["device_token"].startswith("prism_dev_")
    assert "token=" in body["bridge_url"]

    detail = await client.get("/api/v1/connections/cursor", headers=auth_headers(token))
    assert detail.status_code == 200
    assert detail.json()["connection"]["status"] == "pending"


@pytest.mark.asyncio
async def test_bridge_register_marks_connection_connected(client: AsyncClient):
    _, token, _, _ = await register_user(client)

    started = await client.post(
        "/api/v1/connections/cursor/connect",
        headers=auth_headers(token),
    )
    device_token = started.json()["device_token"]

    registered = await client.post(
        "/api/v1/connections/bridge/register",
        json={
            "device_token": device_token,
            "device_name": "MacBook Pro",
            "connector_slug": "cursor",
        },
    )
    assert registered.status_code == 200
    assert registered.json()["connection"]["status"] == "connected"
    assert registered.json()["connection"]["device_name"] == "MacBook Pro"

    listed = await client.get("/api/v1/connections", headers=auth_headers(token))
    assert listed.json()["connected_count"] == 1


@pytest.mark.asyncio
async def test_disconnect_clears_connection(client: AsyncClient):
    _, token, _, _ = await register_user(client)

    started = await client.post(
        "/api/v1/connections/cursor/connect",
        headers=auth_headers(token),
    )
    device_token = started.json()["device_token"]
    await client.post(
        "/api/v1/connections/bridge/register",
        json={
            "device_token": device_token,
            "device_name": "Workstation",
            "connector_slug": "cursor",
        },
    )

    disconnected = await client.post(
        "/api/v1/connections/cursor/disconnect",
        headers=auth_headers(token),
    )
    assert disconnected.status_code == 200
    assert disconnected.json()["connection"]["status"] == "disconnected"

    listed = await client.get("/api/v1/connections", headers=auth_headers(token))
    assert listed.json()["connected_count"] == 0


@pytest.mark.asyncio
async def test_start_connection_rejects_unknown_connector(client: AsyncClient):
    _, token, _, _ = await register_user(client)

    response = await client.post(
        "/api/v1/connections/not-real/connect",
        headers=auth_headers(token),
    )

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_list_tasks_returns_recent_tasks(client: AsyncClient):
    _, token, _, _ = await register_user(client)

    created = await client.post(
        "/api/v1/tasks",
        headers=auth_headers(token),
        json={"raw_input": "Fix login redirect bug"},
    )
    assert created.status_code == 201

    response = await client.get("/api/v1/tasks", headers=auth_headers(token))
    assert response.status_code == 200
    body = response.json()
    assert len(body) == 1
    assert body[0]["raw_input"] == "Fix login redirect bug"
