import pytest
from httpx import AsyncClient

from app.index.structural_queue import process_structural_queue_once
from app.intelligence.hashing import sha256_text, symbol_id
from tests.conftest import auth_headers, register_user


@pytest.mark.asyncio
async def test_delete_project_cascades_intelligence(client: AsyncClient, tmp_path):
    _, token, _, _ = await register_user(client)
    repo = tmp_path / "del-repo"
    repo.mkdir()
    (repo / "app.py").write_text("def fn():\n    pass\n", encoding="utf-8")

    created = await client.post(
        "/api/v1/registry/projects",
        headers=auth_headers(token),
        json={"name": "Delete Me", "root_path": str(repo)},
    )
    project_id = created.json()["id"]

    pair = await client.post("/api/v1/agent/pair", headers=auth_headers(token), json={"name": "dev"})
    device_token = pair.json()["device_token"]
    sig = sha256_text("def fn():")
    sid = symbol_id(project_id, "app.py", "fn", sig)

    ingest = await client.post(
        "/api/v1/agent/index/batch",
        headers={"Authorization": f"Bearer {device_token}"},
        json={
            "project_id": project_id,
            "merkle_root": "r",
            "index_generation": 1,
            "batch_seq": 1,
            "status": "ready_structural",
            "upserts": {
                "files": [{"path": "app.py", "content_hash": "h", "language": "python"}],
                "symbols": [{
                    "symbol_id": sid, "file_path": "app.py", "kind": "function",
                    "name": "fn", "qualified_name": "fn", "start_line": 1, "end_line": 1,
                    "signature": "def fn():", "signature_hash": sig,
                }],
                "edges": [],
            },
        },
    )
    assert ingest.status_code == 202
    assert await process_structural_queue_once() is True

    deleted = await client.delete(
        f"/api/v1/registry/projects/{project_id}",
        headers=auth_headers(token),
    )
    assert deleted.status_code == 204

    listed = await client.get("/api/v1/registry/projects", headers=auth_headers(token))
    assert all(p["id"] != project_id for p in listed.json())
