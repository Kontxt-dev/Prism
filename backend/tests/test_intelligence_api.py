from pathlib import Path
from uuid import uuid4

import pytest
from httpx import AsyncClient

from app.intelligence.hashing import sha256_text, symbol_id
from tests.conftest import auth_headers, register_user


def _sample_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "sample-repo"
    repo.mkdir()
    (repo / "hello.py").write_text(
        "def greet(name: str) -> str:\n    return f'hello {name}'\n",
        encoding="utf-8",
    )
    return repo


@pytest.mark.asyncio
async def test_connect_and_list_projects(client: AsyncClient, tmp_path: Path):
    _, token, _, _ = await register_user(client)
    repo = _sample_repo(tmp_path)

    created = await client.post(
        "/api/v1/registry/projects",
        headers=auth_headers(token),
        json={"name": "Sample", "root_path": str(repo)},
    )
    assert created.status_code == 201
    project = created.json()
    assert project["name"] == "Sample"
    assert project["index_status"] == "indexing_structural"

    listed = await client.get("/api/v1/registry/projects", headers=auth_headers(token))
    assert listed.status_code == 200
    assert len(listed.json()) == 1


@pytest.mark.asyncio
async def test_pair_agent_and_ingest_batch(client: AsyncClient, tmp_path: Path):
    _, token, _, _ = await register_user(client)
    repo = _sample_repo(tmp_path)

    project_res = await client.post(
        "/api/v1/registry/projects",
        headers=auth_headers(token),
        json={"name": "Agent Repo", "root_path": str(repo)},
    )
    project_id = project_res.json()["id"]

    pair = await client.post(
        "/api/v1/agent/pair",
        headers=auth_headers(token),
        json={"name": "dev-machine"},
    )
    assert pair.status_code == 201
    device_token = pair.json()["device_token"]
    assert device_token.startswith("prism_dev_")

    sig_hash = sha256_text("def greet(name: str) -> str:")
    sid = symbol_id(project_id, "hello.py", "greet", sig_hash)
    batch = {
        "project_id": project_id,
        "merkle_root": "merkle-root-1",
        "index_generation": 1,
        "batch_seq": 1,
        "status": "ready_structural",
        "upserts": {
            "files": [
                {
                    "path": "hello.py",
                    "content_hash": "file-hash",
                    "language": "python",
                }
            ],
            "symbols": [
                {
                    "symbol_id": sid,
                    "file_path": "hello.py",
                    "kind": "function",
                    "name": "greet",
                    "qualified_name": "greet",
                    "start_line": 1,
                    "end_line": 2,
                    "signature": "def greet(name: str) -> str:",
                    "signature_hash": sig_hash,
                }
            ],
            "edges": [],
        },
        "deletes": {"paths": [], "symbol_ids": []},
        "renames": [],
        "vectors": [],
    }

    ingest = await client.post(
        "/api/v1/agent/index/batch",
        headers={"Authorization": f"Bearer {device_token}"},
        json=batch,
    )
    assert ingest.status_code == 200
    body = ingest.json()
    assert body["applied"] is True
    assert body["symbol_count"] == 1

    status = await client.get(
        f"/api/v1/registry/projects/{project_id}/status",
        headers=auth_headers(token),
    )
    assert status.status_code == 200
    assert status.json()["symbol_count"] == 1


@pytest.mark.asyncio
async def test_resolve_symbol_and_search(client: AsyncClient, tmp_path: Path):
    _, token, _, _ = await register_user(client)
    repo = _sample_repo(tmp_path)

    project_res = await client.post(
        "/api/v1/registry/projects",
        headers=auth_headers(token),
        json={"name": "Query Repo", "root_path": str(repo)},
    )
    project_id = project_res.json()["id"]

    pair = await client.post(
        "/api/v1/agent/pair",
        headers=auth_headers(token),
        json={"name": "dev"},
    )
    device_token = pair.json()["device_token"]
    sig_hash = sha256_text("def greet(name: str) -> str:")
    sid = symbol_id(project_id, "hello.py", "greet", sig_hash)

    await client.post(
        "/api/v1/agent/index/batch",
        headers={"Authorization": f"Bearer {device_token}"},
        json={
            "project_id": project_id,
            "merkle_root": "root",
            "index_generation": 1,
            "batch_seq": 1,
            "status": "ready_structural",
            "upserts": {
                "files": [{"path": "hello.py", "content_hash": "h", "language": "python"}],
                "symbols": [
                    {
                        "symbol_id": sid,
                        "file_path": "hello.py",
                        "kind": "function",
                        "name": "greet",
                        "qualified_name": "greet",
                        "start_line": 1,
                        "end_line": 2,
                        "signature": "def greet(name: str) -> str:",
                        "signature_hash": sig_hash,
                    }
                ],
                "edges": [],
            },
        },
    )

    resolved = await client.get(
        f"/api/v1/intelligence/projects/{project_id}/symbols/resolve",
        headers=auth_headers(token),
        params={"path": "hello.py", "line": 1},
    )
    assert resolved.status_code == 200
    assert resolved.json()["qualified_name"] == "greet"

    search = await client.get(
        f"/api/v1/intelligence/projects/{project_id}/search",
        headers=auth_headers(token),
        params={"q": "greet", "mode": "lexical"},
    )
    assert search.status_code == 200
    hits = search.json()["hits"]
    assert hits
    assert hits[0]["qualified_name"] == "greet"


@pytest.mark.asyncio
async def test_agent_files_only_batch_enriches_symbols(client: AsyncClient, tmp_path: Path):
    _, token, _, _ = await register_user(client)
    repo = _sample_repo(tmp_path)

    project_res = await client.post(
        "/api/v1/registry/projects",
        headers=auth_headers(token),
        json={"name": "Enriched", "root_path": str(repo)},
    )
    project_id = project_res.json()["id"]

    pair = await client.post(
        "/api/v1/agent/pair",
        headers=auth_headers(token),
        json={"name": "dev"},
    )
    device_token = pair.json()["device_token"]

    ingest = await client.post(
        "/api/v1/agent/index/batch",
        headers={"Authorization": f"Bearer {device_token}"},
        json={
            "project_id": project_id,
            "merkle_root": "root",
            "index_generation": 1,
            "batch_seq": 1,
            "status": "ready_structural",
            "upserts": {
                "files": [{"path": "hello.py", "content_hash": "hash", "language": "python"}],
                "symbols": [],
                "edges": [],
            },
        },
    )
    assert ingest.status_code == 200
    assert ingest.json()["symbol_count"] >= 1

    search = await client.get(
        f"/api/v1/intelligence/projects/{project_id}/search",
        headers=auth_headers(token),
        params={"q": "greet", "mode": "lexical"},
    )
    assert search.status_code == 200
    assert search.json()["hits"]


@pytest.mark.asyncio
async def test_agent_batch_rejects_user_token(client: AsyncClient, tmp_path: Path):
    _, token, _, _ = await register_user(client)
    repo = _sample_repo(tmp_path)
    project_res = await client.post(
        "/api/v1/registry/projects",
        headers=auth_headers(token),
        json={"name": "Secure", "root_path": str(repo)},
    )
    project_id = project_res.json()["id"]

    response = await client.post(
        "/api/v1/agent/index/batch",
        headers=auth_headers(token),
        json={
            "project_id": project_id,
            "index_generation": 1,
            "batch_seq": 1,
            "status": "ready_structural",
        },
    )
    assert response.status_code == 401
