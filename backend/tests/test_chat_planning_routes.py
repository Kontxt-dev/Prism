"""Chat canvas planning routes + MCP plan_feature dispatch."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from httpx import AsyncClient

from app.planning.ledger import new_ledger
from app.planning.planning_loop import PlanningOrchestrator, PlanningTurnResult
from app.planning.status import STATUS_QUESTIONING, STATUS_READY
from app.services.chat_service import ChatService
from tests.conftest import auth_headers, register_user

QUESTION = {
    "id": "D1",
    "header": "Retry",
    "question": "Where should enrichment retries live?",
    "multi_select": False,
    "recommended": "queue",
    "options": [
        {
            "id": "queue",
            "label": "Queue-level retry (recommended)",
            "description": "Match worker/queue architecture.",
            "implies": "MODIFY backend/app/index/enrichment_queue.py",
        },
        {
            "id": "gateway",
            "label": "Gateway-level retry",
            "description": "Extend llm_gateway timeout retry.",
            "implies": "MODIFY backend/app/infrastructure/llm_gateway.py",
        },
        {
            "id": "regenerate",
            "label": "None of these — show different options",
            "description": "Do not type.",
            "implies": "",
        },
    ],
}


def _parse_sse(text: str) -> list[dict]:
    events: list[dict] = []
    for line in text.splitlines():
        if not line.startswith("data: "):
            continue
        payload = line[6:].strip()
        if not payload or payload == "[DONE]":
            continue
        events.append(json.loads(payload))
    return events


async def _enhance_conversation(client: AsyncClient, token: str, tmp_path: Path) -> tuple[str, str]:
    repo = tmp_path / f"repo-{uuid4().hex[:8]}"
    repo.mkdir()
    (repo / "hello.py").write_text("def greet():\n    return 1\n", encoding="utf-8")
    created = await client.post(
        "/api/v1/registry/projects",
        headers=auth_headers(token),
        json={"name": "Planning", "root_path": str(repo)},
    )
    assert created.status_code == 201, created.text
    project_id = created.json()["id"]
    conv = await client.post(
        "/api/v1/chat/conversations",
        headers=auth_headers(token),
        json={"project_id": project_id, "mode": "enhance"},
    )
    assert conv.status_code == 200, conv.text
    return conv.json()["id"], project_id


CONTRACT = """# Implementation contract

## Intent
- Goal: add retry

## Decisions
- (index) tests required — (no path)

## Architecture
- Design A: queue

## Complete CHANGE SET
- (none)

## Per-file contract
- (none)

## Task ladder
1. Re-read the CHANGE SET

## Invariants / constraints
- Match analog files.

## Definition of done
- Tests for retry.

## ABSTAIN
(empty)
"""


@pytest.mark.asyncio
async def test_generate_yields_questions_without_canvas(client: AsyncClient, tmp_path: Path, monkeypatch):
    _, token, _, _ = await register_user(client)
    conv_id, _ = await _enhance_conversation(client, token, tmp_path)

    async def fake_draft(self, *, user_id, project_id, draft, db_session=None, ledger=None):
        state = ledger or new_ledger(draft)
        state.status = STATUS_QUESTIONING
        state.task_ledger["pending_questions"] = [QUESTION]
        state.task_ledger["shown_inferences"] = [{"claim": "FastAPI already", "confidence": 0.9}]
        return PlanningTurnResult(
            ledger=state,
            questions=[QUESTION],
            inferences=[{"claim": "FastAPI already", "confidence": 0.9}],
        )

    monkeypatch.setattr(PlanningOrchestrator, "run_from_draft", fake_draft)

    res = await client.post(
        f"/api/v1/chat/conversations/{conv_id}/canvas/generate",
        headers=auth_headers(token),
        json={"draft_text": "add retry for failed enrichments"},
    )
    assert res.status_code == 200, res.text
    events = _parse_sse(res.text)
    types = [e.get("type") for e in events]
    assert "data-questions" in types
    assert "text-delta" not in types
    q_event = next(e for e in events if e.get("type") == "data-questions")
    assert q_event["data"]["questions"][0]["id"] == "D1"

    detail = await client.get(
        f"/api/v1/chat/conversations/{conv_id}",
        headers=auth_headers(token),
    )
    body = detail.json()
    assert body["planning_status"] == "questioning"
    assert body["pending_questions"][0]["id"] == "D1"
    assert body.get("canvas_content") in (None, "")


@pytest.mark.asyncio
async def test_stale_round_returns_409(client: AsyncClient, tmp_path: Path, monkeypatch):
    _, token, _, _ = await register_user(client)
    conv_id, _ = await _enhance_conversation(client, token, tmp_path)

    async def fake_draft(self, *, user_id, project_id, draft, db_session=None, ledger=None):
        state = ledger or new_ledger(draft)
        state.status = STATUS_QUESTIONING
        state.round = 0
        state.task_ledger["pending_questions"] = [QUESTION]
        return PlanningTurnResult(ledger=state, questions=[QUESTION])

    monkeypatch.setattr(PlanningOrchestrator, "run_from_draft", fake_draft)
    await client.post(
        f"/api/v1/chat/conversations/{conv_id}/canvas/generate",
        headers=auth_headers(token),
        json={"draft_text": "add retry"},
    )

    stale = await client.post(
        f"/api/v1/chat/conversations/{conv_id}/canvas/answer",
        headers=auth_headers(token),
        json={"round": 99, "answers": {"D1": ["queue"]}},
    )
    assert stale.status_code == 409
    assert stale.json()["error"] == "conflict"


@pytest.mark.asyncio
async def test_happy_path_streams_canvas(client: AsyncClient, tmp_path: Path, monkeypatch):
    _, token, _, _ = await register_user(client)
    conv_id, _ = await _enhance_conversation(client, token, tmp_path)

    async def fake_draft(self, *, user_id, project_id, draft, db_session=None, ledger=None):
        state = ledger or new_ledger(draft)
        state.status = STATUS_READY
        return PlanningTurnResult(ledger=state, formatted_prompt=CONTRACT, prompt_critic_ok=True)

    monkeypatch.setattr(PlanningOrchestrator, "run_from_draft", fake_draft)
    res = await client.post(
        f"/api/v1/chat/conversations/{conv_id}/canvas/generate",
        headers=auth_headers(token),
        json={"draft_text": "add retry for failed enrichments"},
    )
    assert res.status_code == 200, res.text
    events = _parse_sse(res.text)
    assert any(e.get("type") == "text-delta" for e in events)
    text = "".join(e.get("delta") or "" for e in events if e.get("type") == "text-delta")
    assert "## Intent" in text
    detail = await client.get(f"/api/v1/chat/conversations/{conv_id}", headers=auth_headers(token))
    assert "## Intent" in (detail.json().get("canvas_content") or "")
    assert detail.json()["planning_status"] == "ready"


@pytest.mark.asyncio
async def test_cancel_marks_failed(client: AsyncClient, tmp_path: Path, monkeypatch):
    _, token, _, _ = await register_user(client)
    conv_id, _ = await _enhance_conversation(client, token, tmp_path)

    async def fake_draft(self, *, user_id, project_id, draft, db_session=None, ledger=None):
        state = ledger or new_ledger(draft)
        state.status = STATUS_QUESTIONING
        state.task_ledger["pending_questions"] = [QUESTION]
        return PlanningTurnResult(ledger=state, questions=[QUESTION])

    monkeypatch.setattr(PlanningOrchestrator, "run_from_draft", fake_draft)
    await client.post(
        f"/api/v1/chat/conversations/{conv_id}/canvas/generate",
        headers=auth_headers(token),
        json={"draft_text": "add retry"},
    )
    cancelled = await client.post(
        f"/api/v1/chat/conversations/{conv_id}/canvas/cancel",
        headers=auth_headers(token),
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["planning_status"] == "failed"


@pytest.mark.asyncio
async def test_mcp_descriptors_and_dispatch(client: AsyncClient, monkeypatch):
    _, token, _, _ = await register_user(client)
    listed = await client.get("/api/v1/mcp/tools", headers=auth_headers(token))
    assert listed.status_code == 200, listed.text
    names = {t["name"] for t in listed.json()}
    assert "plan_feature" in names
    assert "plan_feature_answer" in names
    assert "search" in names

    async def fake_sync(self, user_id, *, project_id, query, conversation_id=None):
        return {
            "conversation_id": str(uuid4()),
            "status": "questioning",
            "round": 0,
            "questions": [QUESTION],
            "inferences": [],
            "formatted_prompt": None,
            "change_set": {"modify": [], "create": [], "wire": [], "read": []},
        }

    monkeypatch.setattr(ChatService, "plan_feature_sync", fake_sync)
    called = await client.post(
        "/api/v1/mcp/tools/call",
        headers=auth_headers(token),
        json={
            "name": "plan_feature",
            "arguments": {"project_id": str(uuid4()), "query": "add notifications when enrichment fails"},
        },
    )
    assert called.status_code == 200, called.text
    body = called.json()
    assert body["ok"] is True
    assert body["result"]["status"] == "questioning"
    assert body["result"]["questions"][0]["id"] == "D1"

    async def fake_answer(self, user_id, conversation_id, *, round, answers):
        return {
            "conversation_id": str(conversation_id),
            "status": "ready",
            "round": 1,
            "questions": None,
            "inferences": [],
            "formatted_prompt": CONTRACT,
            "change_set": {"modify": [], "create": [], "wire": [], "read": []},
        }

    monkeypatch.setattr(ChatService, "plan_feature_answer_sync", fake_answer)
    ans = await client.post(
        "/api/v1/mcp/tools/call",
        headers=auth_headers(token),
        json={
            "name": "plan_feature_answer",
            "arguments": {
                "conversation_id": str(uuid4()),
                "round": 0,
                "answers": {"D1": ["queue"]},
            },
        },
    )
    assert ans.status_code == 200
    assert ans.json()["result"]["status"] == "ready"


def test_mcp_payload_shape():
    conv = SimpleNamespace(id=uuid4())
    ledger = new_ledger("add notifications")
    ledger.status = STATUS_READY
    result = PlanningTurnResult(ledger=ledger, formatted_prompt=CONTRACT, questions=[])
    payload = ChatService._planning_mcp_payload(conv, result)  # type: ignore[arg-type]
    assert set(payload) >= {
        "conversation_id",
        "status",
        "questions",
        "inferences",
        "formatted_prompt",
        "change_set",
    }
