import pytest
from httpx import AsyncClient

from tests.conftest import auth_headers, register_user


@pytest.mark.asyncio
async def test_pairing_code_flow(client: AsyncClient):
    _, token, _, _ = await register_user(client)

    code_res = await client.post("/api/v1/agent/pairing-code", headers=auth_headers(token))
    assert code_res.status_code == 200
    code = code_res.json()["code"]
    assert len(code) >= 5

    claim = await client.post(
        "/api/v1/agent/pair/claim",
        json={
            "code": code,
            "hostname": "Test-Laptop",
            "agent_version": "1.0.0",
            "system_info": {"os": "windows", "arch": "amd64", "cpus": 8},
        },
    )
    assert claim.status_code == 201
    body = claim.json()
    assert body["device_token"].startswith("prism_dev_")

    devices = await client.get("/api/v1/agent/devices", headers=auth_headers(token))
    assert devices.status_code == 200
    assert len(devices.json()) == 1
    assert devices.json()[0]["hostname"] == "Test-Laptop"


@pytest.mark.asyncio
async def test_connect_project_from_device_queues_index(client: AsyncClient, tmp_path):
    _, token, _, _ = await register_user(client)
    repo = tmp_path / "my-repo"
    repo.mkdir()
    (repo / "main.py").write_text("def hello():\n    pass\n", encoding="utf-8")

    code_res = await client.post("/api/v1/agent/pairing-code", headers=auth_headers(token))
    code = code_res.json()["code"]
    claim = await client.post(
        "/api/v1/agent/pair/claim",
        json={"code": code, "hostname": "Dev", "agent_version": "1.0.0"},
    )
    device_id = claim.json()["id"]

    devices = await client.get("/api/v1/agent/devices", headers=auth_headers(token))
    device = devices.json()[0]
    device_service_repos = device.get("repos_json") or []

    created = await client.post(
        "/api/v1/registry/projects/from-device",
        headers=auth_headers(token),
        json={
            "device_id": device_id,
            "name": "My Repo",
            "host_root_path": str(repo),
        },
    )
    assert created.status_code == 201
    assert created.json()["source"] == "agent"
    assert created.json()["index_status"] == "indexing_structural"

    heartbeat = await client.post(
        "/api/v1/agent/heartbeat",
        headers={"Authorization": f"Bearer {claim.json()['device_token']}"},
        json={"agent_version": "1.0.0", "repos": device_service_repos or [{"path": str(repo), "name": "my-repo"}]},
    )
    assert heartbeat.status_code == 200
    command = heartbeat.json().get("command")
    assert command is not None
    assert command["action"] == "index"
