from uuid import UUID

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import OutputStyle, PreferencePresetId, ScopeMode
from app.repositories.preference_audit_repository import PreferenceAuditRepository
from app.repositories.project_repository import ProjectRepository
from app.repositories.user_preference_repository import UserPreferenceRepository
from tests.conftest import auth_headers, register_user


async def _create_project(db_session: AsyncSession, user_id: str, name: str = "Auth Service") -> UUID:
    project = await ProjectRepository(db_session).create(
        user_id=UUID(user_id),
        name=name,
        root_path=f"/tmp/{name.lower().replace(' ', '-')}",
    )
    return project.id


@pytest.mark.asyncio
async def test_policy_preview_returns_effective_preferences(client: AsyncClient, db_session: AsyncSession):
    user_id, token, _, _ = await register_user(client)
    project_id = await _create_project(db_session, user_id)

    await client.patch(
        "/api/v1/users/me/preferences",
        headers=auth_headers(token),
        json={"domain_tags": ["feature"], "constraints": "Prefer type hints."},
    )
    await client.patch(
        f"/api/v1/projects/{project_id}/preferences",
        headers=auth_headers(token),
        json={"default_mode": "greenfield", "output_style": "step-by-step"},
    )

    response = await client.get(
        f"/api/v1/users/me/policy-preview?project_id={project_id}",
        headers=auth_headers(token),
    )

    assert response.status_code == 200
    body = response.json()
    assert body["has_project_override"] is True
    assert body["preferences"]["default_mode"] == "greenfield"
    assert body["preferences"]["output_style"] == "step-by-step"
    assert body["preferences"]["domain_tags"] == ["feature"]
    assert body["scope_policy"]["mode"] == "greenfield"


@pytest.mark.asyncio
async def test_skip_onboarding_marks_state(client: AsyncClient):
    _, token, _, _ = await register_user(client)

    response = await client.post("/api/v1/users/me/onboarding/skip", headers=auth_headers(token))
    assert response.status_code == 204

    prefs = await client.get("/api/v1/users/me/preferences", headers=auth_headers(token))
    body = prefs.json()
    assert body["onboarding_skipped"] is True
    assert body["onboarding_completed_at"] is not None


@pytest.mark.asyncio
async def test_onboarding_marks_completed_not_skipped(client: AsyncClient):
    _, token, _, _ = await register_user(client)

    await client.post(
        "/api/v1/users/me/onboarding",
        headers=auth_headers(token),
        json={
            "task_type": "feature",
            "existing_code": "cursor",
            "carefulness": "normal",
            "project_connection": "bridge",
        },
    )

    prefs = await client.get("/api/v1/users/me/preferences", headers=auth_headers(token))
    body = prefs.json()
    assert body["onboarding_skipped"] is False
    assert body["onboarding_completed_at"] is not None


@pytest.mark.asyncio
async def test_reset_learned_clears_learned_fields(client: AsyncClient, db_session: AsyncSession):
    user_id, token, _, _ = await register_user(client)
    uid = UUID(user_id)

    prefs_repo = UserPreferenceRepository(db_session)
    prefs = await prefs_repo.get_by_user_id(uid)
    assert prefs is not None
    prefs.learned_domain_tags = ["python"]
    prefs.learned_constraints = "Prefer explicit type hints"
    prefs.auto_learn_preferences = True
    await db_session.flush()

    response = await client.post(
        "/api/v1/users/me/preferences/reset-learned",
        headers=auth_headers(token),
    )
    assert response.status_code == 200
    body = response.json()
    assert body["learned_domain_tags"] == []
    assert body["learned_constraints"] is None


@pytest.mark.asyncio
async def test_reset_defaults_restores_safe_baseline(client: AsyncClient, db_session: AsyncSession):
    user_id, token, _, _ = await register_user(client)
    uid = UUID(user_id)

    prefs_repo = UserPreferenceRepository(db_session)
    prefs = await prefs_repo.get_by_user_id(uid)
    assert prefs is not None
    prefs.output_style = OutputStyle.CONCISE.value
    prefs.domain_tags = ["legacy"]
    prefs.learned_domain_tags = ["python"]
    prefs.active_preset = PreferencePresetId.MINIMAL_FIX.value
    await db_session.flush()

    response = await client.post(
        "/api/v1/users/me/preferences/reset-defaults",
        headers=auth_headers(token),
    )
    assert response.status_code == 200
    body = response.json()
    assert body["output_style"] == "balanced"
    assert body["domain_tags"] == []
    assert body["learned_domain_tags"] == []
    assert body["active_preset"] is None
    assert body["default_mode"] == "companion"


@pytest.mark.asyncio
async def test_apply_preset_updates_manual_preferences(client: AsyncClient):
    _, token, _, _ = await register_user(client)

    presets = await client.get("/api/v1/users/me/preferences/presets", headers=auth_headers(token))
    assert presets.status_code == 200
    assert any(item["id"] == "minimal-fix" for item in presets.json())

    response = await client.post(
        "/api/v1/users/me/preferences/presets/minimal-fix",
        headers=auth_headers(token),
    )
    assert response.status_code == 200
    body = response.json()
    assert body["active_preset"] == "minimal-fix"
    assert body["output_style"] == "concise"
    assert body["default_mode"] == "companion"
    assert body["change_budget"]["max_files_to_edit"] == 2


@pytest.mark.asyncio
async def test_learning_settings_toggle(client: AsyncClient):
    _, token, _, _ = await register_user(client)

    response = await client.patch(
        "/api/v1/users/me/preferences/learning-settings",
        headers=auth_headers(token),
        json={"auto_learn_preferences": True},
    )
    assert response.status_code == 200
    assert response.json()["auto_learn_preferences"] is True


@pytest.mark.asyncio
async def test_preference_audit_log_records_changes(client: AsyncClient, db_session: AsyncSession):
    user_id, token, _, _ = await register_user(client)

    await client.patch(
        "/api/v1/users/me/preferences",
        headers=auth_headers(token),
        json={"output_style": "detailed"},
    )

    audit = await client.get("/api/v1/users/me/preferences/audit", headers=auth_headers(token))
    assert audit.status_code == 200
    entries = audit.json()
    assert len(entries) >= 1
    assert entries[0]["source"] == "manual"
    assert "output_style" in entries[0]["changed_fields"]


@pytest.mark.asyncio
async def test_project_preferences_crud(client: AsyncClient, db_session: AsyncSession):
    user_id, token, _, _ = await register_user(client)
    project_id = await _create_project(db_session, user_id)

    empty = await client.get(
        f"/api/v1/projects/{project_id}/preferences",
        headers=auth_headers(token),
    )
    assert empty.status_code == 200
    assert empty.json()["default_mode"] is None

    updated = await client.patch(
        f"/api/v1/projects/{project_id}/preferences",
        headers=auth_headers(token),
        json={"default_mode": "indexed", "constraints": "Use existing auth patterns."},
    )
    assert updated.status_code == 200
    body = updated.json()
    assert body["default_mode"] == "indexed"
    assert body["constraints"] == "Use existing auth patterns."

    cleared = await client.delete(
        f"/api/v1/projects/{project_id}/preferences",
        headers=auth_headers(token),
    )
    assert cleared.status_code == 204

    after = await client.get(
        f"/api/v1/projects/{project_id}/preferences",
        headers=auth_headers(token),
    )
    assert after.json()["default_mode"] is None


@pytest.mark.asyncio
async def test_project_preferences_reject_foreign_project(client: AsyncClient, db_session: AsyncSession):
    owner_id, owner_token, _, _ = await register_user(client)
    other_id, other_token, _, _ = await register_user(client)
    project_id = await _create_project(db_session, owner_id)

    response = await client.get(
        f"/api/v1/projects/{project_id}/preferences",
        headers=auth_headers(other_token),
    )
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_get_preferences_includes_governance_fields(client: AsyncClient):
    _, token, _, _ = await register_user(client)

    response = await client.get("/api/v1/users/me/preferences", headers=auth_headers(token))
    assert response.status_code == 200
    body = response.json()
    assert body["learned_domain_tags"] == []
    assert body["auto_learn_preferences"] is False
    assert body["change_budget_version"] == 1
    assert body["onboarding_skipped"] is False
