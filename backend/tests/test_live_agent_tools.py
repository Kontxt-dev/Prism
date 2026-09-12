"""Live desktop-agent read_file/list_files: RPC plumbing and index fallback."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from uuid import uuid4

import pytest
from app.context import live_fs
from app.intelligence.file_listing import ListingResult
from app.intelligence.file_reader import FileReadResult
from app.intelligence.grep_search import GrepResult
from app.services import agent_rpc_client
from app.services.agent_rpc_client import (
    AgentOfflineError,
    AgentRpcClient,
    AgentRpcError,
    AgentRpcTimeoutError,
)
from app.services.chat_service import ChatService


class _FakeConn:
    """Stands in for AgentConnection: records sent requests, never replies."""

    def __init__(self):
        self.pending: dict[str, asyncio.Future] = {}
        self.sent: list[dict] = []

    async def send_request(self, message: dict) -> None:
        self.sent.append(message)


class FakeAssembler:
    def __init__(self):
        self.list_files_calls: list[dict] = []
        self.read_file_calls: list[dict] = []
        self.grep_files_calls: list[dict] = []

    def list_files(self, project_id, *, path, pattern, overlay_project_id=None):
        self.list_files_calls.append({"path": path, "pattern": pattern})
        return ListingResult(kind="tree", path=path or "", files=["app/main.py"], total_files=1)

    def read_file(self, project_id, *, path, symbol=None, start_line=None, end_line=None, overlay_project_id=None):
        self.read_file_calls.append({"path": path})
        return FileReadResult(
            kind="content",
            path=path,
            total_lines=1,
            start_line=1,
            end_line=1,
            lines=[(1, "print('hello')")],
        )

    def grep_files(self, project_id, *, pattern, path=None, case_sensitive=True, overlay_project_id=None):
        self.grep_files_calls.append({"pattern": pattern, "path": path})
        return GrepResult(
            kind="matches",
            pattern=pattern,
            path=path or "",
            matches=[],
            total_matches=0,
        )


def _service(assembler: FakeAssembler) -> ChatService:
    return ChatService(
        conversations=None,  # type: ignore[arg-type]
        messages=None,  # type: ignore[arg-type]
        projects=None,  # type: ignore[arg-type]
        assembler=assembler,  # type: ignore[arg-type]
    )


def _project(device_id=None):
    return SimpleNamespace(id=uuid4(), name="demo", device_id=device_id)


async def _drain(agen):
    return [event async for event in agen]


# --- AgentRpcClient -----------------------------------------------------


@pytest.mark.asyncio
async def test_rpc_client_timeout_cleans_up_pending(monkeypatch):
    conn = _FakeConn()
    monkeypatch.setattr(agent_rpc_client, "get_agent_registry", lambda: SimpleNamespace(get=lambda _id: conn))

    with pytest.raises(AgentRpcTimeoutError):
        await AgentRpcClient().request(uuid4(), "read_file", {"path": "a.py"}, timeout=0.05)

    assert conn.pending == {}


@pytest.mark.asyncio
async def test_rpc_client_offline_when_no_connection(monkeypatch):
    monkeypatch.setattr(agent_rpc_client, "get_agent_registry", lambda: SimpleNamespace(get=lambda _id: None))

    with pytest.raises(AgentOfflineError):
        await AgentRpcClient().request(uuid4(), "read_file", {"path": "a.py"})


@pytest.mark.asyncio
async def test_rpc_client_raises_agent_rpc_error_on_failure_reply(monkeypatch):
    conn = _FakeConn()

    async def _reply_with_error(message):
        conn.pending[message["id"]].set_result({"ok": False, "error": "boom"})

    conn.send_request = _reply_with_error  # type: ignore[assignment]
    monkeypatch.setattr(agent_rpc_client, "get_agent_registry", lambda: SimpleNamespace(get=lambda _id: conn))

    with pytest.raises(AgentRpcError):
        await AgentRpcClient().request(uuid4(), "read_file", {"path": "a.py"})


# --- is_live_available ---------------------------------------------------


@pytest.mark.asyncio
async def test_is_live_available_false_without_device_id():
    assert await live_fs.is_live_available(_project(device_id=None)) is False


@pytest.mark.asyncio
async def test_is_live_available_respects_registry(monkeypatch):
    device_id = uuid4()
    monkeypatch.setattr(
        live_fs, "get_agent_registry", lambda: SimpleNamespace(is_connected=lambda d: d == device_id)
    )
    assert await live_fs.is_live_available(_project(device_id=device_id)) is True
    assert await live_fs.is_live_available(_project(device_id=uuid4())) is False


@pytest.mark.asyncio
async def test_is_live_available_false_when_disabled(monkeypatch):
    device_id = uuid4()
    monkeypatch.setattr(live_fs.settings, "agent_ws_enabled", False)
    monkeypatch.setattr(
        live_fs, "get_agent_registry", lambda: SimpleNamespace(is_connected=lambda d: True)
    )
    assert await live_fs.is_live_available(_project(device_id=device_id)) is False


# --- Fallback wiring through the real dispatch ---------------------------


@pytest.mark.asyncio
async def test_read_file_tool_falls_back_to_index_on_agent_timeout(monkeypatch):
    device_id = uuid4()
    project = _project(device_id=device_id)
    assembler = FakeAssembler()
    service = _service(assembler)

    async def _raise_timeout(*args, **kwargs):
        raise AgentRpcTimeoutError("no reply")

    monkeypatch.setattr("app.services.chat_service.is_live_available", _always_true)
    monkeypatch.setattr("app.services.chat_service.live_read_file", _raise_timeout)

    result_box: dict = {"text": ""}
    events = await _drain(
        service._emit_read_file_tool(
            args={"path": "app/main.py"},
            call_id="call-1",
            call_name="read_file",
            project=project,
            overlay_pid=None,
            seen_reads={},
            tool_rounds=1,
            context_data={},
            reading_status="reading file",
            result_box=result_box,
        )
    )

    output_events = [e for e in events if e["type"] == "tool-output-available"]
    assert len(output_events) == 1
    assert output_events[0]["output"]["source"] == "index"
    assert assembler.read_file_calls == [{"path": "app/main.py"}]


@pytest.mark.asyncio
async def test_read_file_tool_uses_live_source_when_agent_succeeds(monkeypatch):
    device_id = uuid4()
    project = _project(device_id=device_id)
    assembler = FakeAssembler()
    service = _service(assembler)

    async def _live_ok(*args, **kwargs):
        return FileReadResult(
            kind="content", path="app/main.py", total_lines=1, start_line=1, end_line=1,
            lines=[(1, "print('hello')")],
        )

    monkeypatch.setattr("app.services.chat_service.is_live_available", _always_true)
    monkeypatch.setattr("app.services.chat_service.live_read_file", _live_ok)

    result_box: dict = {"text": ""}
    events = await _drain(
        service._emit_read_file_tool(
            args={"path": "app/main.py"},
            call_id="call-1",
            call_name="read_file",
            project=project,
            overlay_pid=None,
            seen_reads={},
            tool_rounds=1,
            context_data={},
            reading_status="reading file",
            result_box=result_box,
        )
    )

    output_events = [e for e in events if e["type"] == "tool-output-available"]
    assert output_events[0]["output"]["source"] == "agent"
    assert assembler.read_file_calls == []


@pytest.mark.asyncio
async def test_list_files_tool_falls_back_to_index_on_agent_offline(monkeypatch):
    device_id = uuid4()
    project = _project(device_id=device_id)
    assembler = FakeAssembler()
    service = _service(assembler)

    async def _raise_offline(*args, **kwargs):
        raise AgentOfflineError("gone")

    monkeypatch.setattr("app.services.chat_service.is_live_available", _always_true)
    monkeypatch.setattr("app.services.chat_service.live_list_files", _raise_offline)

    result_box: dict = {"text": ""}
    events = await _drain(
        service._emit_list_files_tool(
            args={"path": None, "pattern": None},
            call_id="call-2",
            call_name="list_files",
            project=project,
            overlay_pid=None,
            seen_listings={},
            tool_rounds=1,
            result_box=result_box,
        )
    )

    output_events = [e for e in events if e["type"] == "tool-output-available"]
    assert output_events[0]["output"]["source"] == "index"
    assert len(assembler.list_files_calls) == 1


@pytest.mark.asyncio
async def test_list_files_tool_skips_live_path_when_unavailable(monkeypatch):
    project = _project(device_id=None)
    assembler = FakeAssembler()
    service = _service(assembler)

    called = {"live": False}

    async def _should_not_be_called(*args, **kwargs):
        called["live"] = True
        raise AssertionError("live_list_files should not be called when unavailable")

    monkeypatch.setattr("app.services.chat_service.is_live_available", _always_false)
    monkeypatch.setattr("app.services.chat_service.live_list_files", _should_not_be_called)

    result_box: dict = {"text": ""}
    await _drain(
        service._emit_list_files_tool(
            args={},
            call_id="call-3",
            call_name="list_files",
            project=project,
            overlay_pid=None,
            seen_listings={},
            tool_rounds=1,
            result_box=result_box,
        )
    )

    assert called["live"] is False
    assert len(assembler.list_files_calls) == 1


@pytest.mark.asyncio
async def test_grep_tool_falls_back_to_index_on_agent_error(monkeypatch):
    device_id = uuid4()
    project = _project(device_id=device_id)
    assembler = FakeAssembler()
    service = _service(assembler)

    async def _raise_error(*args, **kwargs):
        raise AgentRpcError("boom")

    monkeypatch.setattr("app.services.chat_service.is_live_available", _always_true)
    monkeypatch.setattr("app.services.chat_service.live_grep_files", _raise_error)

    result_box: dict = {"text": ""}
    events = await _drain(
        service._emit_grep_tool(
            args={"pattern": "handleLogin"},
            call_id="call-4",
            call_name="grep_files",
            project=project,
            overlay_pid=None,
            seen_greps={},
            tool_rounds=1,
            result_box=result_box,
        )
    )

    output_events = [e for e in events if e["type"] == "tool-output-available"]
    assert len(output_events) == 1
    assert output_events[0]["output"]["source"] == "index"
    assert assembler.grep_files_calls == [{"pattern": "handleLogin", "path": None}]


@pytest.mark.asyncio
async def test_grep_tool_uses_live_source_when_agent_succeeds(monkeypatch):
    device_id = uuid4()
    project = _project(device_id=device_id)
    assembler = FakeAssembler()
    service = _service(assembler)

    async def _live_ok(*args, **kwargs):
        return GrepResult(
            kind="matches",
            pattern="handleLogin",
            matches=[],
            total_matches=0,
        )

    monkeypatch.setattr("app.services.chat_service.is_live_available", _always_true)
    monkeypatch.setattr("app.services.chat_service.live_grep_files", _live_ok)

    result_box: dict = {"text": ""}
    events = await _drain(
        service._emit_grep_tool(
            args={"pattern": "handleLogin"},
            call_id="call-5",
            call_name="grep_files",
            project=project,
            overlay_pid=None,
            seen_greps={},
            tool_rounds=1,
            result_box=result_box,
        )
    )

    output_events = [e for e in events if e["type"] == "tool-output-available"]
    assert output_events[0]["output"]["source"] == "agent"
    assert assembler.grep_files_calls == []


@pytest.mark.asyncio
async def test_grep_tool_skips_live_path_when_unavailable(monkeypatch):
    project = _project(device_id=None)
    assembler = FakeAssembler()
    service = _service(assembler)

    async def _should_not_be_called(*args, **kwargs):
        raise AssertionError("live_grep_files should not be called when unavailable")

    monkeypatch.setattr("app.services.chat_service.is_live_available", _always_false)
    monkeypatch.setattr("app.services.chat_service.live_grep_files", _should_not_be_called)

    result_box: dict = {"text": ""}
    await _drain(
        service._emit_grep_tool(
            args={"pattern": "handleLogin"},
            call_id="call-6",
            call_name="grep_files",
            project=project,
            overlay_pid=None,
            seen_greps={},
            tool_rounds=1,
            result_box=result_box,
        )
    )

    assert len(assembler.grep_files_calls) == 1


@pytest.mark.asyncio
async def test_grep_tool_requires_pattern():
    project = _project(device_id=None)
    assembler = FakeAssembler()
    service = _service(assembler)

    result_box: dict = {"text": ""}
    events = await _drain(
        service._emit_grep_tool(
            args={"pattern": ""},
            call_id="call-7",
            call_name="grep_files",
            project=project,
            overlay_pid=None,
            seen_greps={},
            tool_rounds=1,
            result_box=result_box,
        )
    )

    assert any(e["type"] == "tool-output-error" for e in events)
    assert assembler.grep_files_calls == []


async def _always_true(*args, **kwargs):
    return True


async def _always_false(*args, **kwargs):
    return False
