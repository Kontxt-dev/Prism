from uuid import UUID

import pytest
from httpx import AsyncClient

from app.db.models.project import Project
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
async def test_repairing_same_hostname_reuses_device(client: AsyncClient):
    _, token, _, _ = await register_user(client)

    code_res = await client.post("/api/v1/agent/pairing-code", headers=auth_headers(token))
    code = code_res.json()["code"]
    first = await client.post(
        "/api/v1/agent/pair/claim",
        json={"code": code, "hostname": "Desk-PC", "agent_version": "1.0.0"},
    )
    assert first.status_code == 201
    first_id = first.json()["id"]

    code_res2 = await client.post("/api/v1/agent/pairing-code", headers=auth_headers(token))
    code2 = code_res2.json()["code"]
    second = await client.post(
        "/api/v1/agent/pair/claim",
        json={"code": code2, "hostname": "Desk-PC", "agent_version": "1.0.1"},
    )
    assert second.status_code == 201
    assert second.json()["id"] == first_id

    devices = await client.get("/api/v1/agent/devices", headers=auth_headers(token))
    assert len(devices.json()) == 1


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
    assert command["root_path"] == str(repo.resolve())


@pytest.mark.asyncio
async def test_connect_project_from_device_preserves_windows_path(client: AsyncClient):
    _, token, _, _ = await register_user(client)

    code_res = await client.post("/api/v1/agent/pairing-code", headers=auth_headers(token))
    code = code_res.json()["code"]
    claim = await client.post(
        "/api/v1/agent/pair/claim",
        json={"code": code, "hostname": "Win-PC", "agent_version": "1.0.0"},
    )
    device_id = claim.json()["id"]
    windows_path = r"C:\Users\Abhijeet Ayush\Desktop\stardust"

    created = await client.post(
        "/api/v1/registry/projects/from-device",
        headers=auth_headers(token),
        json={
            "device_id": device_id,
            "name": "stardust",
            "host_root_path": windows_path,
        },
    )
    assert created.status_code == 201
    body = created.json()
    assert body["host_root_path"] == windows_path
    assert body["root_path"] == windows_path
    assert "/app/" not in body["host_root_path"]

    heartbeat = await client.post(
        "/api/v1/agent/heartbeat",
        headers={"Authorization": f"Bearer {claim.json()['device_token']}"},
        json={"agent_version": "1.0.0", "repos": [{"path": windows_path, "name": "stardust"}]},
    )
    command = heartbeat.json().get("command")
    assert command is not None
    assert command["root_path"] == windows_path


@pytest.mark.asyncio
async def test_hybrid_auto_link_case_insensitive_remote(client: AsyncClient, db_session):
    """GitHub full_name casing must not block agent auto-link to hybrid."""
    user_id, token, _, _ = await register_user(client)
    code_res = await client.post("/api/v1/agent/pairing-code", headers=auth_headers(token))
    claim = await client.post(
        "/api/v1/agent/pair/claim",
        json={
            "code": code_res.json()["code"],
            "hostname": "Case-PC",
            "agent_version": "1.0.0",
        },
    )
    device_token = claim.json()["device_token"]
    local_path = r"C:\Users\developer\Prism"

    project = Project(
        user_id=UUID(user_id),
        name="Prism",
        root_path="/tmp/github/Kontxt-dev/Prism",
        source="github",
        index_status="ready_semantic",
        github_repo_full_name="Kontxt-dev/Prism",
        github_remote_url="https://github.com/Kontxt-dev/Prism",
        index_mode="github_only",
    )
    db_session.add(project)
    await db_session.commit()

    heartbeat_payload = {
        "agent_version": "1.0.0",
        "repos": [
            {
                "path": local_path,
                "name": "Prism",
                "remote_url": "git@github.com:Kontxt-dev/Prism.git",
            }
        ],
    }
    headers = {"Authorization": f"Bearer {device_token}"}
    first = await client.post("/api/v1/agent/heartbeat", headers=headers, json=heartbeat_payload)
    assert first.status_code == 200
    assert first.json()["command"]["action"] == "index"
    assert first.json()["command"]["project_id"] == str(project.id)

    await db_session.refresh(project)
    assert project.index_mode == "hybrid"
    assert project.device_id is not None
    assert project.host_root_path == local_path


@pytest.mark.asyncio
async def test_hybrid_auto_link_only_commands_initial_heartbeat(client: AsyncClient, db_session):
    user_id, token, _, _ = await register_user(client)
    code_res = await client.post("/api/v1/agent/pairing-code", headers=auth_headers(token))
    claim = await client.post(
        "/api/v1/agent/pair/claim",
        json={
            "code": code_res.json()["code"],
            "hostname": "Hybrid-PC",
            "agent_version": "1.0.0",
        },
    )
    device_token = claim.json()["device_token"]
    local_path = r"C:\Users\developer\alloist"

    project = Project(
        user_id=UUID(user_id),
        name="alloist",
        root_path="/tmp/github/owner/alloist",
        source="github",
        index_status="ready_semantic",
        github_repo_full_name="owner/alloist",
        github_remote_url="https://github.com/owner/alloist",
        index_mode="github_only",
    )
    db_session.add(project)
    await db_session.commit()

    heartbeat_payload = {
        "agent_version": "1.0.0",
        "repos": [
            {
                "path": local_path,
                "name": "alloist",
                "remote_url": "git@github.com:owner/alloist.git",
            }
        ],
    }
    headers = {"Authorization": f"Bearer {device_token}"}

    first = await client.post("/api/v1/agent/heartbeat", headers=headers, json=heartbeat_payload)
    assert first.status_code == 200
    assert first.json()["command"] == {
        "action": "index",
        "project_id": str(project.id),
        "root_path": local_path,
    }

    second = await client.post("/api/v1/agent/heartbeat", headers=headers, json=heartbeat_payload)
    assert second.status_code == 200
    assert second.json()["command"] is None

    await db_session.refresh(project)
    assert project.index_mode == "hybrid"
    assert project.device_id is not None
    assert project.host_root_path == local_path
