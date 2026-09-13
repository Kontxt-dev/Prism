import json
from uuid import uuid4

import pytest

from app.project_eval.queue import EVAL_DLQ, EVAL_GROUP, EVAL_QUEUE, process_eval_queue_once
from app.project_eval.coordinator import active_key
from app.infrastructure.redis_client import get_redis
from tests.conftest import auth_headers, register_user
from tests.test_project_eval_access import _insert_project
from httpx import AsyncClient


async def test_one_active_run_409(client: AsyncClient, db_session):
    user_id, token, _, _ = await register_user(client)
    project = await _insert_project(db_session, owner_id=user_id)
    redis = get_redis()
    await redis.set(active_key(project.user_id, project.id, "my_changes"), "1", ex=60)
    res = await client.post(
        f"/api/v1/projects/{project.id}/eval/runs",
        headers=auth_headers(token),
        json={"scope": "my_changes", "head_ref": "feat"},
    )
    assert res.status_code == 409, res.text


async def test_cancel_sets_key(client: AsyncClient, db_session):
    user_id, token, _, _ = await register_user(client)
    project = await _insert_project(db_session, owner_id=user_id)
    created = await client.post(
        f"/api/v1/projects/{project.id}/eval/runs",
        headers=auth_headers(token),
        json={"scope": "my_changes", "head_ref": "feat"},
    )
    assert created.status_code == 202, created.text
    run_id = created.json()["id"]
    cancelled = await client.post(
        f"/api/v1/projects/{project.id}/eval/runs/{run_id}/cancel",
        headers=auth_headers(token),
    )
    assert cancelled.status_code == 200
    redis = get_redis()
    assert await redis.exists(f"project_eval:cancel:{run_id}")


async def test_dlq_after_retries(monkeypatch, client):
    redis = get_redis()
    try:
        await redis.xgroup_create(EVAL_QUEUE, EVAL_GROUP, id="0-0", mkstream=True)
    except Exception:
        pass
    payload = {"run_id": str(uuid4()), "retry_count": 3}
    await redis.xadd(EVAL_QUEUE, {"payload": json.dumps(payload)})

    async def boom(_payload):
        raise RuntimeError("fail")

    monkeypatch.setattr("app.project_eval.queue._run_job", boom)
    processed = await process_eval_queue_once()
    assert processed is True
    assert int(await redis.xlen(EVAL_DLQ) or 0) >= 1
