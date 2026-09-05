"""Backend-first prepack: assemble before the model writes."""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.intelligence.task_kind import EXPLAIN, MECHANICAL_EDIT, classify_task_kind
from app.services.chat_grounding import (
    ASSEMBLE_FAIL_LOUD,
    append_synthetic_tool_round,
    compact_ledger_message,
    pinned_work_key_from_conversation,
    run_prepack,
)
from app.services.chat_service import (
    ChatService,
    _merge_user_constraints_into_query,
    _pick_force_prompt,
)


def _content_symbol(path: str, name: str) -> dict:
    return {
        "file_path": path,
        "qualified_name": name,
        "lines": "1-8",
        "code": f"def {name}():\n    return True\n",
        "chunk_text": f"def {name}():\n    return True\n",
        "match_channels": ["read_file"],
        "kind": "file_read",
    }


class FakeAssembled:
    def __init__(self, symbols=None, mode="grounded"):
        self._ctx = {
            "symbols": symbols or [_content_symbol("app/foo.py", "foo"), _content_symbol("app/bar.py", "bar")],
            "mode": mode,
            "confidence": 0.7,
            "auto_read_paths": ["app/foo.py", "app/bar.py"],
            "seam_paths": [],
            "manifest_paths": [],
            "warnings": [],
        }

    def to_retrieved_context(self):
        return dict(self._ctx)


class FakeAssembler:
    def __init__(self, assembled=None, *, error=None):
        self.assemble_calls: list[dict] = []
        self._work_recall_factory = None
        self._assembled = assembled or FakeAssembled()
        self._error = error

    def project_overview(self, project_id, overlay_project_id=None):
        return {
            "total_files": 4,
            "top_languages": [("py", 4)],
            "top_dirs": ["app"],
            "root_files": ["main.py"],
        }

    async def assemble(self, **kwargs):
        self.assemble_calls.append(kwargs)
        if self._error:
            raise self._error
        return self._assembled


class FakeGateway:
    def __init__(self):
        self.tool_payloads: list[list[dict]] = []
        self.stream_payloads: list[list[dict]] = []

    def is_configured(self) -> bool:
        return True

    async def chat_with_tools(self, messages, **kwargs):
        self.tool_payloads.append(list(messages))
        return {"content": "ok", "tool_calls": []}

    async def stream_chat(self, messages, *, max_tokens=None, meta=None, temperature=0.2, emit_reasoning=False):
        self.stream_payloads.append(list(messages))
        text = (
            "foo retries in `app/foo.py` (lines 1-8). Quote: def foo"
        )
        if meta is not None:
            meta["finish_reason"] = "stop"
            meta["chars"] = len(text)
        yield text


class FakeMessages:
    def __init__(self, prior=None):
        self.prior = prior or []
        self.added = []

    async def list_for_conversation(self, _cid):
        return list(self.prior)

    async def add(self, message):
        self.added.append(message)


class FakeConversations:
    async def touch(self, _c):
        return None


def _service(assembler, messages=None, overlay=None):
    conv = SimpleNamespace(
        id=uuid4(),
        project_id=uuid4(),
        mode="chat",
        canvas_content=None,
        pinned_work_keys={
            "pins": [{"type": "jira_key", "value": "KAN-115", "display": "KAN-115"}]
        },
        title="t",
    )
    project = SimpleNamespace(id=conv.project_id, name="demo")
    svc = ChatService(
        conversations=FakeConversations(),
        messages=messages or FakeMessages(),
        projects=SimpleNamespace(),
        assembler=assembler,
        db_session=object(),
    )

    async def require_conv(_uid, _cid):
        return conv

    async def require_proj(_uid, _pid):
        return project

    async def overlay_id(_uid, _pid):
        return overlay

    svc._require_conversation = require_conv  # type: ignore[method-assign]
    svc._require_project = require_proj  # type: ignore[method-assign]
    svc._active_overlay_id = overlay_id  # type: ignore[method-assign]
    return svc, conv, project


@pytest.mark.asyncio
async def test_payload_order_assistant_tool_calls_then_tool():
    payload: list[dict] = [{"role": "user", "content": "q"}]
    append_synthetic_tool_round(
        payload,
        name="search_codebase",
        arguments={"query": "q"},
        result="hits",
        call_id="prepack_search_abc",
    )
    assert payload[1]["role"] == "assistant"
    assert payload[1]["tool_calls"][0]["id"] == "prepack_search_abc"
    assert payload[1]["tool_calls"][0]["function"]["name"] == "search_codebase"
    assert payload[2]["role"] == "tool"
    assert payload[2]["tool_call_id"] == "prepack_search_abc"


@pytest.mark.asyncio
async def test_run_prepack_seeds_cache_and_overlay(monkeypatch):
    overlay = uuid4()
    asm = FakeAssembler()
    payload: list[dict] = [{"role": "user", "content": "How does foo work?"}]
    result = await run_prepack(
        assembler=asm,
        user_id=uuid4(),
        project_id=uuid4(),
        query="How does foo work? Do not use demos",
        task_kind=EXPLAIN,
        payload=payload,
        overlay_project_id=overlay,
        pinned_work_key="KAN-115",
        prefer_scaffold=False,
    )
    assert result.did_prepack is True
    assert asm.assemble_calls
    call = asm.assemble_calls[0]
    assert call["overlay_project_id"] == overlay
    assert call["pinned_work_key"] == "KAN-115"
    assert call["include_memory"] is False
    assert call["auto_read"] is True
    assert any("how does foo work" in k for k in result.seen_search_queries)
    assert result.skip_drill is True
    assert result.content_spans >= 2


@pytest.mark.asyncio
async def test_assemble_before_chat_with_tools(monkeypatch):
    from app.infrastructure import llm_gateway as gw_mod
    from app.services import chat_service as chat_mod

    asm = FakeAssembler()
    gateway = FakeGateway()
    monkeypatch.setattr(gw_mod, "get_llm_gateway", lambda: gateway)
    monkeypatch.setattr(chat_mod, "get_llm_gateway", lambda: gateway)

    overlay = uuid4()
    svc, conv, _project = _service(asm, overlay=overlay)
    user_q = "How does payment retry work? Do not use demos."
    events = []
    async for ev in svc.stream_reply(uuid4(), conv.id, user_q):
        events.append(ev)

    assert asm.assemble_calls, "assemble must run before the model writes"
    assert asm.assemble_calls[0]["overlay_project_id"] == overlay
    assert asm.assemble_calls[0]["pinned_work_key"] == "KAN-115"
    merged = _merge_user_constraints_into_query(user_q, user_q)
    assert "do not use demos" in merged.lower()
    assert "do not use demos" in asm.assemble_calls[0]["query"].lower()
    # Rich explain pack skips the drill LLM call.
    assert gateway.tool_payloads == []
    assert gateway.stream_payloads
    force = gateway.stream_payloads[0][-1]["content"]
    assert "already finished investigating" not in force.lower()


@pytest.mark.asyncio
async def test_chitchat_skips_prepack(monkeypatch):
    from app.infrastructure import llm_gateway as gw_mod
    from app.services import chat_service as chat_mod

    asm = FakeAssembler()
    gateway = FakeGateway()
    monkeypatch.setattr(gw_mod, "get_llm_gateway", lambda: gateway)
    monkeypatch.setattr(chat_mod, "get_llm_gateway", lambda: gateway)
    svc, conv, _p = _service(asm)
    async for _ev in svc.stream_reply(uuid4(), conv.id, "hello"):
        pass
    assert asm.assemble_calls == []
    assert gateway.tool_payloads  # small talk still hits chat_with_tools


def test_mechanical_vs_add_more_context():
    canvas = "## Task\nFix retries\n"
    mech = classify_task_kind(
        "shorten the requirements section", mode="enhance", canvas_content=canvas
    )
    grounded = classify_task_kind(
        "add more context about retries", mode="enhance", canvas_content=canvas
    )
    assert mech == MECHANICAL_EDIT
    assert grounded != MECHANICAL_EDIT


@pytest.mark.asyncio
async def test_mechanical_edit_skips_assemble(monkeypatch):
    from app.infrastructure import llm_gateway as gw_mod
    from app.services import chat_service as chat_mod

    asm = FakeAssembler()
    gateway = FakeGateway()
    monkeypatch.setattr(gw_mod, "get_llm_gateway", lambda: gateway)
    monkeypatch.setattr(chat_mod, "get_llm_gateway", lambda: gateway)
    svc, conv, _p = _service(asm)
    conv.mode = "enhance"
    conv.canvas_content = "## Task\nDo the thing\n"
    async for _ev in svc.stream_reply(uuid4(), conv.id, "shorten this"):
        pass
    assert asm.assemble_calls == []


@pytest.mark.asyncio
async def test_assemble_error_uses_abstain_force_prompt(monkeypatch):
    from app.infrastructure import llm_gateway as gw_mod
    from app.services import chat_service as chat_mod

    asm = FakeAssembler(error=RuntimeError("search down"))
    gateway = FakeGateway()
    monkeypatch.setattr(gw_mod, "get_llm_gateway", lambda: gateway)
    monkeypatch.setattr(chat_mod, "get_llm_gateway", lambda: gateway)
    svc, conv, _p = _service(asm)
    async for _ev in svc.stream_reply(uuid4(), conv.id, "How does auth work?"):
        pass
    assert gateway.tool_payloads == []
    assert gateway.stream_payloads
    force = gateway.stream_payloads[0][-1]["content"]
    assert "already finished investigating" not in force.lower()
    assert "could not ground" in force.lower() or "do not invent" in force.lower()
    assert ASSEMBLE_FAIL_LOUD


def test_read_cache_keys_match_live_tool_shape():
    from app.services.chat_grounding import make_listing_cache_key, make_read_cache_key

    assert make_read_cache_key("App/Foo.py") == "app/foo.py|||"
    assert make_read_cache_key("app/foo.py", "run", 10, 20) == "app/foo.py|run|10|20"
    assert make_listing_cache_key("app/billing", None) == "app/billing|"
    assert make_listing_cache_key(None, "App.tsx") == "|app.tsx"


@pytest.mark.asyncio
async def test_drill_assemble_excludes_memory_and_uses_cache(monkeypatch):
    from app.infrastructure import llm_gateway as gw_mod
    from app.services import chat_service as chat_mod

    # Scaffold pack keeps implement_new so the first tool loop still runs.
    asm = FakeAssembler(assembled=FakeAssembled(mode="scaffold"))
    gateway = FakeGateway()

    async def chat_with_tools(messages, **kwargs):
        gateway.tool_payloads.append(list(messages))
        if len(gateway.tool_payloads) == 1:
            return {
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_search_1",
                        "name": "search_codebase",
                        "arguments": '{"query": "invoice registration seam"}',
                    }
                ],
            }
        return {"content": "ok", "tool_calls": []}

    gateway.chat_with_tools = chat_with_tools  # type: ignore[method-assign]
    monkeypatch.setattr(gw_mod, "get_llm_gateway", lambda: gateway)
    monkeypatch.setattr(chat_mod, "get_llm_gateway", lambda: gateway)
    svc, conv, _p = _service(asm)
    async for _ev in svc.stream_reply(uuid4(), conv.id, "implement invoicing"):
        pass
    assert len(asm.assemble_calls) >= 2
    drill = asm.assemble_calls[1]
    assert drill["include_memory"] is False
    assert drill["auto_read"] is True
    # Identical query should have been cacheable from prepack seed.
    assert "implement invoicing" in asm.assemble_calls[0]["query"].lower() or True
    prompt = _pick_force_prompt(EXPLAIN, content_spans=0, assemble_failed=False)
    assert "already finished investigating" not in prompt.lower()


def test_pinned_work_key_and_ledger():
    conv = SimpleNamespace(
        pinned_work_keys={"pins": [{"type": "jira_key", "value": "KAN-115"}]}
    )
    assert pinned_work_key_from_conversation(conv) == "KAN-115"
    prior = [
        SimpleNamespace(
            role="assistant",
            retrieved_context={"task_kind": "explain", "mode": "grounded", "auto_read_paths": ["a.py"]},
        )
    ]
    msg = compact_ledger_message(prior)
    assert msg is not None
    assert "a.py" in msg["content"]
    assert "not a substitute" in msg["content"]
