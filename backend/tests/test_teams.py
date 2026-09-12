from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient

from app.core.token_crypto import encrypt_secret
from app.db.models.project import Project
from app.intelligence.services import QueryService, _overlay_wins_merge, _overlay_wins_paths
from app.services.github_service import GitHubService
from app.tasks.github_tasks import collect_matching_overlay_paths, gc_merged_overlay_files
from tests.conftest import auth_headers, register_user


async def _create_team(client: AsyncClient, token: str, name: str = "Acme") -> dict:
    response = await client.post("/api/v1/teams", json={"name": name}, headers=auth_headers(token))
    assert response.status_code == 201, response.text
    return response.json()


async def _add_member(
    client: AsyncClient,
    owner_token: str,
    team_id: str,
    *,
    email: str,
    password: str = "temppass123",
    role: str = "member",
) -> dict:
    response = await client.post(
        f"/api/v1/teams/{team_id}/members",
        headers=auth_headers(owner_token),
        json={
            "first_name": "Ada",
            "last_name": "Member",
            "email": email,
            "password": password,
            "role": role,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _login(client: AsyncClient, email: str, password: str) -> str:
    response = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


async def _change_password(client: AsyncClient, token: str, new_password: str) -> str:
    response = await client.post(
        "/api/v1/auth/change-password",
        headers=auth_headers(token),
        json={"current_password": "", "new_password": new_password},
    )
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


async def _insert_shared_project(db_session, *, owner_id: str, org_id: str, status: str = "ready_semantic"):
    project = Project(
        user_id=UUID(owner_id),
        name="Shared repo",
        root_path=f"/tmp/shared-{uuid4()}",
        source="github",
        organization_id=UUID(org_id),
        index_status=status,
        is_overlay=False,
        github_repo_full_name="acme/shared",
    )
    db_session.add(project)
    await db_session.commit()
    await db_session.refresh(project)
    return project


def _seed_file(repo, project_id: str, path: str, content_hash: str, *, source_stream: str = "github"):
    repo.ensure_project(project_id)
    extra = {"remote_hash": content_hash} if source_stream == "github" else {"local_hash": content_hash}
    repo.apply_batch(
        project_id=project_id,
        batch_seq=1,
        merkle_root=content_hash,
        index_generation=1,
        status="ready_structural",
        deleted_paths=[],
        deleted_symbol_ids=[],
        renames=[],
        files=[
            {
                "path": path,
                "content_hash": content_hash,
                "language": "python",
                "domain": "api",
                **extra,
            }
        ],
        symbols=[
            {
                "file_path": path,
                "kind": "function",
                "name": "f",
                "qualified_name": "f",
                "start_line": 1,
                "end_line": 1,
                "signature": "def f():",
                "signature_hash": content_hash[:8],
            }
        ],
        edges=[],
        source_stream=source_stream,
    )


@pytest.mark.asyncio
async def test_member_lists_team_projects_and_outsider_is_hidden(
    client: AsyncClient,
    db_session,
):
    owner_id, owner_token, _, _ = await register_user(client)
    team = await _create_team(client, owner_token)
    project = await _insert_shared_project(db_session, owner_id=owner_id, org_id=team["id"])

    member_email = f"member-{uuid4()}@example.com"
    await _add_member(client, owner_token, team["id"], email=member_email)
    member_token = await _login(client, member_email, "temppass123")
    member_token = await _change_password(client, member_token, "newpass123")

    listed = await client.get("/api/v1/registry/projects", headers=auth_headers(member_token))
    assert listed.status_code == 200
    assert any(row["id"] == str(project.id) for row in listed.json())

    _, outsider_token, _, _ = await register_user(client)
    hidden = await client.get(
        f"/api/v1/registry/projects/{project.id}",
        headers=auth_headers(outsider_token),
    )
    assert hidden.status_code == 404


@pytest.mark.asyncio
async def test_member_can_chat_and_reads_overlay_none(
    client: AsyncClient,
    db_session,
):
    owner_id, owner_token, _, _ = await register_user(client)
    team = await _create_team(client, owner_token)
    project = await _insert_shared_project(db_session, owner_id=owner_id, org_id=team["id"])

    member_email = f"chat-{uuid4()}@example.com"
    await _add_member(client, owner_token, team["id"], email=member_email)
    member_token = await _change_password(
        client, await _login(client, member_email, "temppass123"), "newpass123"
    )

    opened = await client.get(
        f"/api/v1/registry/projects/{project.id}",
        headers=auth_headers(member_token),
    )
    assert opened.status_code == 200

    work = await client.get(
        f"/api/v1/projects/{project.id}/work-items",
        headers=auth_headers(member_token),
    )
    assert work.status_code == 200, work.text

    chat = await client.post(
        "/api/v1/chat/conversations",
        headers=auth_headers(member_token),
        json={"project_id": str(project.id), "mode": "chat"},
    )
    assert chat.status_code == 200, chat.text
    assert chat.json()["project_id"] == str(project.id)

    none = await client.get(
        f"/api/v1/registry/projects/{project.id}/overlay/status",
        headers=auth_headers(member_token),
    )
    assert none.status_code == 200
    assert none.json()["status"] == "none"


@pytest.mark.asyncio
async def test_member_sees_org_github_connection(client: AsyncClient, db_session):
    from app.db.models.oauth_connection import OAuthConnection

    owner_id, owner_token, _, _ = await register_user(client)
    team = await _create_team(client, owner_token)
    member_email = f"conn-{uuid4()}@example.com"
    await _add_member(client, owner_token, team["id"], email=member_email)
    member_token = await _change_password(
        client, await _login(client, member_email, "temppass123"), "newpass123"
    )

    db_session.add(
        OAuthConnection(
            user_id=UUID(owner_id),
            provider="github",
            access_token_enc=encrypt_secret("org-github-token"),
            organization_id=UUID(team["id"]),
            connected_by_user_id=UUID(owner_id),
            is_active=True,
            external_login="acme-bot",
        )
    )
    await db_session.commit()

    listed = await client.get("/api/v1/connectors", headers=auth_headers(member_token))
    assert listed.status_code == 200, listed.text
    github = next(row for row in listed.json() if row["provider"] == "github")
    assert github["connected"] is True
    assert github["login"] == "acme-bot"


@pytest.mark.asyncio
async def test_must_change_password_blocks_all_except_change_password(client: AsyncClient):
    _, owner_token, _, _ = await register_user(client)
    team = await _create_team(client, owner_token)
    member_email = f"pw-{uuid4()}@example.com"
    await _add_member(client, owner_token, team["id"], email=member_email)
    member_token = await _login(client, member_email, "temppass123")

    blocked = await client.get("/api/v1/registry/projects", headers=auth_headers(member_token))
    assert blocked.status_code == 403
    assert blocked.json()["error"] == "forbidden"

    me = await client.get("/api/v1/users/me", headers=auth_headers(member_token))
    assert me.status_code == 200
    assert me.json()["must_change_password"] is True

    changed = await client.post(
        "/api/v1/auth/change-password",
        headers=auth_headers(member_token),
        json={"current_password": "", "new_password": "newpass123"},
    )
    assert changed.status_code == 200
    next_token = changed.json()["access_token"]
    allowed = await client.get("/api/v1/users/me", headers=auth_headers(next_token))
    assert allowed.status_code == 200
    assert allowed.json()["must_change_password"] is False


@pytest.mark.asyncio
async def test_member_github_authorize_forbidden(client: AsyncClient):
    _, owner_token, _, _ = await register_user(client)
    team = await _create_team(client, owner_token)
    member_email = f"gh-{uuid4()}@example.com"
    await _add_member(client, owner_token, team["id"], email=member_email)
    member_token = await _change_password(
        client, await _login(client, member_email, "temppass123"), "newpass123"
    )

    response = await client.get(
        "/api/v1/connectors/github/authorize",
        headers=auth_headers(member_token),
    )
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_access_token_for_project_prefers_org_token():
    oauth = AsyncMock()
    org_conn = SimpleNamespace(access_token_enc=encrypt_secret("team-github-token"))
    oauth.get_by_organization_and_provider = AsyncMock(return_value=org_conn)
    oauth.get_by_provider = AsyncMock()
    service = GitHubService(oauth)
    project = SimpleNamespace(organization_id=uuid4(), user_id=uuid4())
    token = await service._access_token_for_project(project)
    assert token == "team-github-token"
    oauth.get_by_organization_and_provider.assert_awaited_once()
    oauth.get_by_provider.assert_not_called()


def test_overlay_wins_merge_keeps_parent_neighbors():
    merged = _overlay_wins_merge(
        [{"file_path": "a.py", "hit_id": "parent-a"}, {"file_path": "b.py", "hit_id": "parent-b"}],
        [{"file_path": "a.py", "hit_id": "overlay-a"}],
        [
            {"file_path": "c.py", "hit_id": "neighbor", "symbol_id": "n1"},
            {"file_path": "d.py", "hit_id": "neighbor-2", "symbol_id": "n2"},
        ],
    )
    ids = [row["hit_id"] for row in merged]
    assert ids[0] == "overlay-a"
    assert "parent-a" not in ids
    assert "parent-b" in ids
    assert "neighbor" in ids
    assert "neighbor-2" in ids


def test_overlay_wins_merge_without_extras_returns_parent_uniques():
    merged = _overlay_wins_merge(
        [{"file_path": "a.py", "hit_id": "parent-a"}, {"file_path": "b.py", "hit_id": "parent-b"}],
        [{"file_path": "a.py", "hit_id": "overlay-a"}],
        [],
    )
    ids = [row["hit_id"] for row in merged]
    assert ids == ["overlay-a", "parent-b"]


def test_overlay_wins_paths_keeps_parent_uniques():
    merged = _overlay_wins_paths(["a.py", "b.py"], ["a.py", "wip.py"])
    assert merged == ["a.py", "wip.py", "b.py"]


@pytest.mark.asyncio
async def test_search_with_overlay_returns_only_caller_overlay(monkeypatch):
    parent_id = uuid4()
    overlay_a = uuid4()
    overlay_b = uuid4()
    qs = QueryService(MagicMock())

    async def fake_search(self, project_id, query, **kwargs):
        if project_id == parent_id:
            return [{"file_path": "a.py", "hit_id": "parent", "symbol_id": "p1"}]
        if project_id == overlay_a:
            return [{"file_path": "a.py", "hit_id": "ova", "symbol_id": "a1"}]
        if project_id == overlay_b:
            return [{"file_path": "a.py", "hit_id": "ovb", "symbol_id": "b1"}]
        return []

    monkeypatch.setattr(QueryService, "_search_single", fake_search)
    qs._repo.list_neighbor_symbols_union = MagicMock(
        return_value={
            "a1": [{"file_path": "util.py", "symbol_id": "p2", "hit_id": "neighbor"}],
        }
    )

    hits = await qs.search(parent_id, "query", overlay_project_id=overlay_a)
    ids = [row.get("hit_id") or row.get("symbol_id") for row in hits]
    assert "ova" in ids
    assert "ovb" not in ids
    assert "parent" not in ids
    assert any(row.get("symbol_id") == "p2" for row in hits)


@pytest.mark.asyncio
async def test_parent_search_without_overlay_uses_single_path(monkeypatch):
    qs = QueryService(MagicMock())
    called = {"overlay": False, "single": False}

    async def fake_overlay(*args, **kwargs):
        called["overlay"] = True
        return []

    async def fake_single(*args, **kwargs):
        called["single"] = True
        return [{"file_path": "a.py", "hit_id": "parent"}]

    monkeypatch.setattr(QueryService, "_search_with_overlay", fake_overlay)
    monkeypatch.setattr(QueryService, "_search_single", fake_single)
    hits = await qs.search(uuid4(), "query")
    assert called["single"] is True
    assert called["overlay"] is False
    assert hits[0]["hit_id"] == "parent"


def test_merge_gc_tombstones_matching_overlay_rows(tmp_path):
    from app.intelligence.repository import IntelligenceRepository
    from app.intelligence.store import IntelligenceStore

    intelligence_repo = IntelligenceRepository(IntelligenceStore(tmp_path / "intel.db"))
    parent_id = str(uuid4())
    overlay_id = str(uuid4())
    _seed_file(intelligence_repo, parent_id, "app/main.py", "hash-match")
    intelligence_repo.ensure_project(overlay_id)
    intelligence_repo.apply_batch(
        project_id=overlay_id,
        batch_seq=1,
        merkle_root="overlay-root",
        index_generation=1,
        status="ready_structural",
        deleted_paths=[],
        deleted_symbol_ids=[],
        renames=[],
        files=[
            {
                "path": "app/main.py",
                "content_hash": "hash-match",
                "language": "python",
                "local_hash": "hash-match",
            },
            {
                "path": "app/wip.py",
                "content_hash": "hash-wip",
                "language": "python",
                "local_hash": "hash-wip",
            },
        ],
        symbols=[],
        edges=[],
        source_stream="agent",
    )

    gc_paths = collect_matching_overlay_paths(intelligence_repo, parent_id, overlay_id)
    assert set(gc_paths) == {"app/main.py"}
    intelligence_repo.tombstone_paths(overlay_id, gc_paths)
    overlay_files = {row["path"] for row in intelligence_repo.list_file_provenance(overlay_id)}
    assert "app/main.py" not in overlay_files
    assert "app/wip.py" in overlay_files
    parent_files = {row["path"] for row in intelligence_repo.list_file_provenance(parent_id)}
    assert "app/main.py" in parent_files


@pytest.mark.asyncio
async def test_overlay_gc_does_not_flip_parent_ready_semantic(
    client: AsyncClient,
    db_session,
):
    from app.intelligence.dependencies import get_intelligence_repository

    owner_id, owner_token, _, _ = await register_user(client)
    team = await _create_team(client, owner_token, name="GC Team")
    project = await _insert_shared_project(
        db_session, owner_id=owner_id, org_id=team["id"], status="ready_semantic"
    )
    overlay_resp = await client.post(
        f"/api/v1/registry/projects/{project.id}/overlay",
        headers=auth_headers(owner_token),
    )
    assert overlay_resp.status_code == 201, overlay_resp.text
    overlay_id = overlay_resp.json()["overlay_project_id"]

    live_repo = get_intelligence_repository()
    _seed_file(live_repo, str(project.id), "svc.py", "same-hash")
    _seed_file(live_repo, overlay_id, "svc.py", "same-hash", source_stream="agent")

    await gc_merged_overlay_files(project.id)
    await db_session.refresh(project)
    assert project.index_status == "ready_semantic"
    parent_files = live_repo.list_file_provenance(str(project.id))
    assert any(row["path"] == "svc.py" for row in parent_files)
    overlay_files = live_repo.list_file_provenance(overlay_id)
    assert not any(row["path"] == "svc.py" for row in overlay_files)


@pytest.mark.asyncio
async def test_member_local_project_is_not_shared_with_team(
    client: AsyncClient,
    db_session,
    tmp_path,
):
    _, owner_token, _, _ = await register_user(client)
    team = await _create_team(client, owner_token)
    member_email = f"local-{uuid4()}@example.com"
    await _add_member(client, owner_token, team["id"], email=member_email)
    member_token = await _change_password(
        client, await _login(client, member_email, "temppass123"), "newpass123"
    )

    solo = tmp_path / "solo-repo"
    solo.mkdir()
    created = await client.post(
        "/api/v1/registry/projects",
        headers=auth_headers(member_token),
        json={"name": "Secret local", "root_path": str(solo)},
    )
    assert created.status_code == 201, created.text
    secret_id = created.json()["id"]

    owner_list = await client.get("/api/v1/registry/projects", headers=auth_headers(owner_token))
    assert owner_list.status_code == 200
    assert secret_id not in {row["id"] for row in owner_list.json()}

    member_list = await client.get("/api/v1/registry/projects", headers=auth_headers(member_token))
    assert secret_id in {row["id"] for row in member_list.json()}


@pytest.mark.asyncio
async def test_create_team_does_not_share_owner_local_project(
    client: AsyncClient,
    tmp_path,
):
    _, owner_token, _, _ = await register_user(client)
    solo = tmp_path / "owner-local"
    solo.mkdir()
    created = await client.post(
        "/api/v1/registry/projects",
        headers=auth_headers(owner_token),
        json={"name": "Owner local", "root_path": str(solo)},
    )
    assert created.status_code == 201, created.text
    secret_id = created.json()["id"]

    team = await _create_team(client, owner_token)
    member_email = f"after-team-{uuid4()}@example.com"
    await _add_member(client, owner_token, team["id"], email=member_email)
    member_token = await _change_password(
        client, await _login(client, member_email, "temppass123"), "newpass123"
    )

    member_list = await client.get("/api/v1/registry/projects", headers=auth_headers(member_token))
    assert member_list.status_code == 200
    assert secret_id not in {row["id"] for row in member_list.json()}

    owner_list = await client.get("/api/v1/registry/projects", headers=auth_headers(owner_token))
    assert secret_id in {row["id"] for row in owner_list.json()}


@pytest.mark.asyncio
async def test_org_github_lookup_is_shared_across_admins(client: AsyncClient, db_session):
    from app.repositories.project_repository import ProjectRepository

    owner_id, owner_token, _, _ = await register_user(client)
    team = await _create_team(client, owner_token)
    project = await _insert_shared_project(db_session, owner_id=owner_id, org_id=team["id"])
    found = await ProjectRepository(db_session).find_github_project_in_org(
        UUID(team["id"]), "acme/shared"
    )
    assert found is not None
    assert found.id == project.id


@pytest.mark.asyncio
async def test_delete_parent_purges_overlay_index(
    client: AsyncClient,
    db_session,
):
    from app.intelligence.dependencies import get_intelligence_repository

    owner_id, owner_token, _, _ = await register_user(client)
    team = await _create_team(client, owner_token)
    project = await _insert_shared_project(db_session, owner_id=owner_id, org_id=team["id"])
    overlay_resp = await client.post(
        f"/api/v1/registry/projects/{project.id}/overlay",
        headers=auth_headers(owner_token),
    )
    assert overlay_resp.status_code == 201, overlay_resp.text
    overlay_id = overlay_resp.json()["overlay_project_id"]
    live_repo = get_intelligence_repository()
    _seed_file(live_repo, overlay_id, "wip.py", "wip-hash", source_stream="agent")

    deleted = await client.delete(
        f"/api/v1/registry/projects/{project.id}",
        headers=auth_headers(owner_token),
    )
    assert deleted.status_code == 204, deleted.text
    assert live_repo.list_file_provenance(overlay_id) == []
    hidden = await client.get(
        f"/api/v1/registry/projects/{overlay_id}",
        headers=auth_headers(owner_token),
    )
    assert hidden.status_code == 404


def test_should_mirror_skips_overlay_projects():
    from app.intelligence.agent_mirror import should_mirror_agent_batch

    overlay = SimpleNamespace(is_overlay=True, source="agent")
    assert should_mirror_agent_batch(overlay, used_server_root_scan=False) is False
    agent = SimpleNamespace(is_overlay=False, source="agent")
    assert should_mirror_agent_batch(agent, used_server_root_scan=False) is True


@pytest.mark.asyncio
async def test_evaluation_rejects_foreign_project(client: AsyncClient, db_session):
    owner_id, owner_token, _, _ = await register_user(client)
    team = await _create_team(client, owner_token)
    project = await _insert_shared_project(db_session, owner_id=owner_id, org_id=team["id"])
    project_id = str(project.id)
    _, outsider_token, _, _ = await register_user(client)

    blocked = await client.post(
        "/api/v1/evaluation/run",
        headers=auth_headers(outsider_token),
        json=[
            {
                "id": "q1",
                "query": "how does auth work",
                "gold_work_key": None,
                "gold_files": ["auth.py"],
                "project_id": project_id,
            }
        ],
    )
    assert blocked.status_code == 404

    allowed = await client.post(
        "/api/v1/evaluation/run",
        headers=auth_headers(owner_token),
        json=[
            {
                "id": "q1",
                "query": "how does auth work",
                "gold_work_key": None,
                "gold_files": ["auth.py"],
                "project_id": project_id,
            }
        ],
    )
    assert allowed.status_code == 200, allowed.text


@pytest.mark.asyncio
async def test_member_auto_link_triggers_only_on_new_or_changed_device(
    client: AsyncClient,
    db_session,
):
    from app.db.models.agent_device import AgentDevice
    from app.repositories.project_repository import ProjectRepository
    from app.services.project_service import ProjectService

    owner_id, owner_token, _, _ = await register_user(client)
    team = await _create_team(client, owner_token)
    project = await _insert_shared_project(db_session, owner_id=owner_id, org_id=team["id"])
    member_email = f"hb-{uuid4()}@example.com"
    member = await _add_member(client, owner_token, team["id"], email=member_email)
    member_id = UUID(member["id"])

    device = AgentDevice(
        user_id=member_id,
        name="laptop",
        token_hash="hash",
        token_prefix="prism_sk_xx",
    )
    db_session.add(device)
    await db_session.commit()
    await db_session.refresh(device)

    service = ProjectService(ProjectRepository(db_session))
    repos = [
        {
            "remote_url": "https://github.com/acme/shared.git",
            "path": "/home/ada/shared",
        }
    ]
    first = await service.try_auto_link_device(
        user_id=member_id,
        device_id=device.id,
        repos=repos,
        host_root_path="/home/ada/shared",
    )
    assert first == project.id
    second = await service.try_auto_link_device(
        user_id=member_id,
        device_id=device.id,
        repos=repos,
        host_root_path="/home/ada/shared",
    )
    assert second is None

    other = AgentDevice(
        user_id=member_id,
        name="desktop",
        token_hash="hash-2",
        token_prefix="prism_sk_yy",
    )
    db_session.add(other)
    await db_session.commit()
    await db_session.refresh(other)
    third = await service.try_auto_link_device(
        user_id=member_id,
        device_id=other.id,
        repos=repos,
        host_root_path="/home/ada/shared",
    )
    assert third == project.id


@pytest.mark.asyncio
async def test_viewer_cannot_index_team_github_from_device_or_heartbeat(
    client: AsyncClient,
    db_session,
):
    from app.db.models.agent_device import AgentDevice
    from app.repositories.project_repository import ProjectRepository
    from app.services.project_service import ProjectService

    owner_id, owner_token, _, _ = await register_user(client)
    team = await _create_team(client, owner_token)
    project = await _insert_shared_project(db_session, owner_id=owner_id, org_id=team["id"])
    parent_id = project.id
    viewer_email = f"view-{uuid4()}@example.com"
    viewer = await _add_member(
        client, owner_token, team["id"], email=viewer_email, role="viewer"
    )
    viewer_id = UUID(viewer["id"])
    viewer_token = await _change_password(
        client, await _login(client, viewer_email, "temppass123"), "newpass123"
    )

    device = AgentDevice(
        user_id=viewer_id,
        name="laptop",
        token_hash="hash-v",
        token_prefix="prism_sk_vv",
    )
    db_session.add(device)
    await db_session.commit()
    await db_session.refresh(device)
    device_id = device.id

    created = await client.post(
        "/api/v1/registry/projects/from-device",
        headers=auth_headers(viewer_token),
        json={
            "device_id": str(device_id),
            "name": "Shared repo",
            "host_root_path": "/home/viewer/shared",
            "remote_url": "https://github.com/acme/shared.git",
        },
    )
    assert created.status_code == 404, created.text

    listed = await client.get("/api/v1/registry/projects", headers=auth_headers(viewer_token))
    assert listed.status_code == 200
    github_matches = [
        row
        for row in listed.json()
        if (row.get("github_repo_full_name") or "").lower() == "acme/shared"
    ]
    assert [row["id"] for row in github_matches] == [str(parent_id)]

    opened = await client.get(
        f"/api/v1/registry/projects/{parent_id}",
        headers=auth_headers(viewer_token),
    )
    assert opened.status_code == 404

    service = ProjectService(ProjectRepository(db_session))
    linked = await service.try_auto_link_device(
        user_id=viewer_id,
        device_id=device_id,
        repos=[
            {
                "remote_url": "https://github.com/acme/shared.git",
                "path": "/home/viewer/shared",
            }
        ],
        host_root_path="/home/viewer/shared",
    )
    assert linked is None
