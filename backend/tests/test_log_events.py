"""Cross-surface log evidence cards (EventResolver → log_events)."""

from __future__ import annotations

from app.schemas.gpt import GPTContextResponse, GPTLogEvent
from app.work.recall.log_events import (
    format_log_events_markdown,
    hit_to_log_event,
    hits_to_log_events,
    is_persistable_log_entity,
    is_usable_log_event,
    is_usable_log_hit,
)


def test_repo_path_from_log_frame_strips_docker_workdir() -> None:
    from app.intelligence.path_normalize import repo_path_from_log_frame

    assert repo_path_from_log_frame("/app/main.py") == "main.py"
    assert repo_path_from_log_frame("/usr/src/app/api/tasks.py") == "api/tasks.py"
    assert repo_path_from_log_frame("main.py") == "main.py"


def test_hit_to_log_event_normalizes_container_top_file() -> None:
    hit = {
        "kind": "log",
        "file_path": "elasticsearch-log",
        "qualified_name": "NoneType on DELETE",
        "chunk_text": "Message: boom\nStack:\nFile \"/app/main.py\", line 200",
        "source": "memory",
        "metadata": {
            "provider": "elasticsearch",
            "top_file": "/app/main.py",
            "route": "/api/tasks/1",
            "status_code": "500",
            "stack_preview": 'File "/app/main.py", line 200, in delete_task',
        },
    }
    card = hit_to_log_event(hit)
    assert card["top_file"] == "main.py"


def test_hit_to_log_event_maps_assembler_hit() -> None:
    hit = {
        "kind": "log",
        "file_path": "elasticsearch-log",
        "qualified_name": "TimeoutError in checkout",
        "chunk_text": "Level: error\nMessage: payment timed out\nStack:\nFile \"pay.py\", line 1",
        "source": "live",
        "score": 0.9,
        "metadata": {
            "provider": "elasticsearch",
            "level": "error",
            "service": "checkout",
            "top_file": "pay.py",
            "stack_preview": 'File "pay.py", line 1',
            "external_id": "es:sig:abc",
        },
    }
    card = hit_to_log_event(hit)
    assert card["provider"] == "elasticsearch"
    assert card["source"] == "live"
    assert card["level"] == "error"
    assert card["service"] == "checkout"
    assert card["top_file"] == "pay.py"
    assert card["stack_preview"]
    assert "payment" in (card["message"] or "")


def test_is_usable_log_event_rejects_hollow_placeholder() -> None:
    assert not is_usable_log_event(
        {
            "title": "log event",
            "message": "log event",
            "level": "ERROR",
            "service": "unknown",
            "source": "stale_cache",
        }
    )
    assert is_usable_log_event(
        {
            "title": "KeyError change_log",
            "message": "KeyError: 'change_log'",
            "route": "/api/tasks/1",
            "status_code": "500",
            "http_method": "DELETE",
        }
    )


def test_hits_to_log_events_drops_hollow_stale_cache() -> None:
    hits = [
        {
            "kind": "log",
            "file_path": "elasticsearch-log-cache",
            "qualified_name": "log event",
            "source": "stale_cache",
            "stale_cache": True,
            "chunk_text": "Level: ERROR\nService: unknown\nSample 1: log event",
            "metadata": {
                "provider": "elasticsearch",
                "level": "ERROR",
                "service": "unknown",
            },
        },
        {
            "kind": "log",
            "file_path": "splunk-log",
            "qualified_name": "DELETE /api/tasks/{id} — ValueError",
            "source": "live",
            "chunk_text": (
                "Message: DELETE /api/tasks/1 -> 500 ValueError\n"
                "Route: /api/tasks/1\nStatus: 500"
            ),
            "metadata": {
                "provider": "splunk",
                "level": "ERROR",
                "service": "task-api",
                "http_method": "DELETE",
                "route": "/api/tasks/1",
                "status_code": "500",
                "exception_type": "ValueError",
            },
        },
    ]
    events = hits_to_log_events(hits, limit=5)
    assert len(events) == 1
    assert events[0]["provider"] == "splunk"
    assert events[0]["http_method"] == "DELETE" or events[0]["route"] == "/api/tasks/1"
    assert not is_usable_log_hit(hits[0])
    assert is_usable_log_hit(hits[1])


def test_persistable_entity_skips_hollow_title() -> None:
    from app.work.adapters.base import NormalizedWorkEntity

    hollow = NormalizedWorkEntity(
        entity_type="log",
        provider="elasticsearch",
        external_id="es:hollow",
        title="log event",
        body_raw="Level: ERROR\nService: unknown",
        status="error",
        external_url=None,
        metadata_json={"level": "ERROR", "service": "unknown", "message": None},
    )
    rich = NormalizedWorkEntity(
        entity_type="log",
        provider="splunk",
        external_id="splunk:del",
        title="DELETE /api/tasks/1 — boom",
        body_raw="Message: boom",
        status="error",
        external_url=None,
        metadata_json={
            "http_method": "DELETE",
            "route": "/api/tasks/1",
            "message": "boom on delete",
            "exception_type": "ValueError",
        },
    )
    assert not is_persistable_log_entity(hollow)
    assert is_persistable_log_entity(rich)


def test_hits_to_log_events_filters_non_logs() -> None:
    hits = [
        {"kind": "symbol", "file_path": "app/x.py", "qualified_name": "foo"},
        {
            "kind": "log",
            "file_path": "splunk-log-cache",
            "qualified_name": "boom",
            "stale_cache": True,
            "source": "stale_cache",
            "chunk_text": "Message: boom",
            "metadata": {"provider": "splunk", "level": "WARNING"},
        },
    ]
    events = hits_to_log_events(hits)
    assert len(events) == 1
    assert events[0]["provider"] == "splunk"
    assert events[0]["source"] == "stale_cache"


def test_hits_to_log_events_dedupes_preferring_live() -> None:
    hits = [
        {
            "kind": "log",
            "file_path": "elasticsearch-log-cache",
            "qualified_name": "TimeoutError in checkout",
            "source": "stale_cache",
            "score": 0.5,
            "chunk_text": "Message: old",
            "metadata": {
                "provider": "elasticsearch",
                "external_id": "es:sig:abc",
                "service": "checkout",
                "top_file": "pay.py",
            },
        },
        {
            "kind": "log",
            "file_path": "elasticsearch-log",
            "qualified_name": "TimeoutError in checkout",
            "source": "live",
            "score": 0.9,
            "chunk_text": "Message: fresh",
            "metadata": {
                "provider": "elasticsearch",
                "external_id": "es:sig:abc",
                "service": "checkout",
                "top_file": "pay.py",
            },
        },
        {
            "kind": "log",
            "file_path": "elasticsearch-log",
            "qualified_name": "other",
            "source": "live",
            "chunk_text": "Message: other",
            "metadata": {"provider": "elasticsearch", "external_id": "es:sig:other"},
        },
    ]
    events = hits_to_log_events(hits, limit=8)
    assert len(events) == 2
    by_id = {e["external_id"]: e for e in events}
    assert by_id["es:sig:abc"]["source"] == "live"
    assert "fresh" in (by_id["es:sig:abc"]["message"] or "")


def test_format_log_events_markdown() -> None:
    text = format_log_events_markdown(
        [
            {
                "provider": "elasticsearch",
                "source": "live",
                "level": "error",
                "service": "api",
                "title": "ValueError in delete",
                "top_file": "tasks.py",
                "message": "missing id",
                "stack_preview": 'File "tasks.py", line 42',
            }
        ]
    )
    assert "elasticsearch/live" in text
    assert "tasks.py" in text
    assert "missing id" in text
    empty = format_log_events_markdown([])
    assert "No application log evidence" in empty


def test_gpt_log_event_schema_on_context_response() -> None:
    from uuid import uuid4

    resp = GPTContextResponse(
        session_id=uuid4(),
        project_id=uuid4(),
        project_name="demo",
        query="why delete failed",
        symbols=[],
        log_events=[
            GPTLogEvent(
                provider="elasticsearch",
                source="live",
                title="error",
                level="error",
                service="api",
            )
        ],
    )
    assert len(resp.log_events) == 1
    assert resp.log_events[0].provider == "elasticsearch"


def test_assembler_event_resolver_gate_independent_of_include_work() -> None:
    """Regression: logs must not require include_work (extension auto_gate)."""
    import inspect

    from app.context import assembler as asm

    src = inspect.getsource(asm.ContextAssembler.assemble)
    assert "run_event_resolver and db_session is not None" in src
    assert "run_event_resolver and include_work" not in src
    assert "seed_code_hits_from_logs" in src
    assert "log_code_seed" in src
