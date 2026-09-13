from uuid import UUID, uuid4

from httpx import AsyncClient

from app.db.models.project import Project
from app.db.models.project_overlay import ProjectOverlay
from tests.conftest import auth_headers, register_user


async def _create_team(client: AsyncClient, token: str, name: str = "EvalCo") -> dict:
    response = await client.post("/api/v1/teams", json={"name": name}, headers=auth_headers(token))
    assert response.status_code == 201, response.text
    return response.json()


async def _add_member(client, owner_token, team_id, *, email, role="member", password="temppass123"):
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


async def _login(client, email, password) -> str:
    response = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


async def _change_password(client, token, new_password) -> str:
    response = await client.post(
        "/api/v1/auth/change-password",
        headers=auth_headers(token),
        json={"current_password": "", "new_password": new_password},
    )
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


async def _insert_project(db_session, *, owner_id, org_id=None, status="ready_semantic", github=True):
    project = Project(
        user_id=UUID(owner_id),
        name="Eval repo",
        root_path=f"/tmp/eval-{uuid4()}",
        source="github",
        organization_id=UUID(org_id) if org_id else None,
        index_status=status,
        is_overlay=False,
        github_repo_full_name="acme/eval" if github else None,
        github_default_branch="main",
        index_generation=1,
    )
    db_session.add(project)
    await db_session.commit()
    await db_session.refresh(project)
    return project


async def test_member_cannot_entire_project(client: AsyncClient, db_session):
    owner_id, owner_token, _, _ = await register_user(client)
    team = await _create_team(client, owner_token)
    email = f"mem-{uuid4()}@ex.com"
    await _add_member(client, owner_token, team["id"], email=email, role="member")
    member_token = await _change_password(
        client, await _login(client, email, "temppass123"), "securepass123"
    )
    project = await _insert_project(db_session, owner_id=owner_id, org_id=team["id"])
    pid = str(project.id)
    res = await client.post(
        f"/api/v1/projects/{pid}/eval/runs",
        headers=auth_headers(member_token),
        json={"scope": "entire_project"},
    )
    assert res.status_code == 403, res.text


async def test_viewer_get_only_team_report(client: AsyncClient, db_session):
    owner_id, owner_token, _, _ = await register_user(client)
    team = await _create_team(client, owner_token)
    email = f"view-{uuid4()}@ex.com"
    await _add_member(client, owner_token, team["id"], email=email, role="viewer")
    viewer_token = await _change_password(
        client, await _login(client, email, "temppass123"), "securepass123"
    )
    project = await _insert_project(db_session, owner_id=owner_id, org_id=team["id"])
    pid = str(project.id)
    denied = await client.post(
        f"/api/v1/projects/{pid}/eval/runs",
        headers=auth_headers(viewer_token),
        json={"scope": "my_changes", "head_ref": "feat"},
    )
    assert denied.status_code in {403, 404}, denied.text
    report = await client.get(
        f"/api/v1/projects/{pid}/eval/team-report",
        headers=auth_headers(viewer_token),
    )
    assert report.status_code == 404


async def test_overlay_run_is_private_to_creator(client: AsyncClient, db_session):
    owner_id, owner_token, _, _ = await register_user(client)
    team = await _create_team(client, owner_token)
    email = f"mem-{uuid4()}@ex.com"
    await _add_member(client, owner_token, team["id"], email=email, role="member")
    member_token = await _change_password(
        client, await _login(client, email, "temppass123"), "securepass123"
    )
    project = await _insert_project(db_session, owner_id=owner_id, org_id=team["id"])
    overlay_project = Project(
        user_id=UUID(owner_id),
        name="overlay",
        root_path=f"/tmp/eval-ov-{uuid4()}",
        source="agent",
        organization_id=UUID(team["id"]),
        index_status="ready_semantic",
        is_overlay=True,
        index_generation=1,
    )
    db_session.add(overlay_project)
    await db_session.commit()
    await db_session.refresh(overlay_project)
    db_session.add(
        ProjectOverlay(
            parent_project_id=project.id,
            user_id=UUID(owner_id),
            overlay_project_id=overlay_project.id,
            status="ready",
            last_merkle="abc123",
        )
    )
    await db_session.commit()
    pid = str(project.id)
    created = await client.post(
        f"/api/v1/projects/{pid}/eval/runs",
        headers=auth_headers(owner_token),
        json={"scope": "my_changes"},
    )
    assert created.status_code in {200, 202}, created.text
    run_id = created.json()["id"]
    hidden = await client.get(
        f"/api/v1/projects/{pid}/eval/runs/{run_id}",
        headers=auth_headers(member_token),
    )
    assert hidden.status_code == 404, hidden.text


async def test_solo_owner_can_both_scopes(client: AsyncClient, db_session):
    user_id, token, _, _ = await register_user(client)
    project = await _insert_project(db_session, owner_id=user_id, org_id=None)
    pid = str(project.id)
    my_changes = await client.post(
        f"/api/v1/projects/{pid}/eval/runs",
        headers=auth_headers(token),
        json={"scope": "my_changes", "head_ref": "feat"},
    )
    assert my_changes.status_code in {200, 202}, my_changes.text
    entire = await client.post(
        f"/api/v1/projects/{pid}/eval/runs",
        headers=auth_headers(token),
        json={"scope": "entire_project", "force": True},
    )
    assert entire.status_code in {200, 202}, entire.text


async def test_index_not_ready_409(client: AsyncClient, db_session):
    user_id, token, _, _ = await register_user(client)
    project = await _insert_project(db_session, owner_id=user_id, status="pending")
    res = await client.post(
        f"/api/v1/projects/{project.id}/eval/runs",
        headers=auth_headers(token),
        json={"scope": "my_changes", "head_ref": "feat"},
    )
    assert res.status_code == 409


async def test_viewer_cannot_handoff_published_finding(client: AsyncClient, db_session):
    from datetime import UTC, datetime

    from app.db.models.project_eval import ProjectEvalFinding, ProjectEvalRun

    owner_id, owner_token, _, _ = await register_user(client)
    team = await _create_team(client, owner_token)
    email = f"view-{uuid4()}@ex.com"
    await _add_member(client, owner_token, team["id"], email=email, role="viewer")
    viewer_token = await _change_password(
        client, await _login(client, email, "temppass123"), "securepass123"
    )
    project = await _insert_project(db_session, owner_id=owner_id, org_id=team["id"])
    run = ProjectEvalRun(
        org_id=UUID(team["id"]),
        project_id=project.id,
        created_by=UUID(owner_id),
        scope="entire_project",
        status="completed",
        index_generation=1,
        published_at=datetime.now(UTC),
        summary={"counts": {"fail": 1, "unknown": 0}, "settings_hash": "s"},
    )
    db_session.add(run)
    await db_session.commit()
    await db_session.refresh(run)
    finding = ProjectEvalFinding(
        run_id=run.id,
        fingerprint="a" * 64,
        area="live",
        stage="live",
        severity="high",
        verdict="fail",
        candidate_kind="http_entrypoint",
        title="HTTP oracle failed (500)",
        body="connected then 500",
        evidence=[{"path": "app.py", "start_line": 1, "end_line": 1, "snippet": ""}],
        how_to_verify="hit it",
        signal="oracle",
    )
    db_session.add(finding)
    await db_session.commit()
    await db_session.refresh(finding)
    pid = str(project.id)
    visible = await client.get(
        f"/api/v1/projects/{pid}/eval/runs/{run.id}",
        headers=auth_headers(viewer_token),
    )
    assert visible.status_code == 200, visible.text
    denied = await client.post(
        f"/api/v1/projects/{pid}/eval/findings/{finding.id}/chat",
        headers=auth_headers(viewer_token),
    )
    assert denied.status_code in {403, 404}, denied.text
