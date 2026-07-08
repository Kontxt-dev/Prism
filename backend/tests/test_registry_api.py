"""Integration tests for project registry API (F17)."""
from __future__ import annotations

from uuid import uuid4

import pytest
from httpx import AsyncClient

from tests.conftest import auth_headers, register_user


@pytest.mark.asyncio
async def test_connect_project_creates_registry_entry(client: AsyncClient, tmp_path):
    _, token, _, _ = await register_user(client)
    root = tmp_path / "myapp"
    root.mkdir()
    (root / "main.py").write_text("print('hi')\n", encoding="utf-8")

    response = await client.post(
        "/api/v1/registry/projects",
        headers=auth_headers(token),
        json={"name": "My App", "root_path": str(root)},
    )

    assert response.status_code == 201
    body = response.json()
    assert body["name"] == "My App"
    assert body["root_path"] == str(root)
    assert body["index_status"] in ("pending", "indexing_fast", "indexing")


@pytest.mark.asyncio
async def test_list_and_get_project(client: AsyncClient, tmp_path):
    _, token, _, _ = await register_user(client)
    root = tmp_path / f"proj-{uuid4().hex[:8]}"
    root.mkdir()

    created = await client.post(
        "/api/v1/registry/projects",
        headers=auth_headers(token),
        json={"name": "Listed", "root_path": str(root)},
    )
    project_id = created.json()["id"]

    listed = await client.get("/api/v1/registry/projects", headers=auth_headers(token))
    assert listed.status_code == 200
    ids = [p["id"] for p in listed.json()["projects"]]
    assert project_id in ids

    detail = await client.get(
        f"/api/v1/registry/projects/{project_id}",
        headers=auth_headers(token),
    )
    assert detail.status_code == 200
    assert detail.json()["name"] == "Listed"


@pytest.mark.asyncio
async def test_reindex_enqueues_scan(client: AsyncClient, tmp_path):
    _, token, _, _ = await register_user(client)
    root = tmp_path / f"reindex-{uuid4().hex[:8]}"
    root.mkdir()
    (root / "app.py").write_text("x=1\n", encoding="utf-8")

    created = await client.post(
        "/api/v1/registry/projects",
        headers=auth_headers(token),
        json={"name": "Reindex Me", "root_path": str(root)},
    )
    project_id = created.json()["id"]

    reindex = await client.post(
        f"/api/v1/registry/projects/{project_id}/reindex",
        headers=auth_headers(token),
        params={"deep": "false"},
    )
    assert reindex.status_code == 200
    assert reindex.json()["message"] == "Fast scan enqueued"


@pytest.mark.asyncio
async def test_relevant_files_requires_indexed_project(client: AsyncClient, tmp_path):
    _, token, _, _ = await register_user(client)
    root = tmp_path / f"rel-{uuid4().hex[:8]}"
    root.mkdir()

    created = await client.post(
        "/api/v1/registry/projects",
        headers=auth_headers(token),
        json={"name": "Retrieve", "root_path": str(root)},
    )
    project_id = created.json()["id"]

    response = await client.post(
        f"/api/v1/registry/projects/{project_id}/relevant-files",
        headers=auth_headers(token),
        json={"task": "fix authentication login bug"},
    )
    assert response.status_code == 200
    assert isinstance(response.json(), list)
