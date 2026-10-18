"""Chat/MCP context block must surface runtime log evidence."""

from __future__ import annotations

from app.context.prompt_block import format_context_block


def test_format_context_block_includes_runtime_log_events() -> None:
    block = format_context_block(
        {
            "project_name": "task-api",
            "query_class": "identifier",
            "confidence": 0.55,
            "symbols": [
                {
                    "qualified_name": "update_task",
                    "file_path": "main.py",
                    "lines": "183-185",
                    "summary": "update handler",
                    "code": "def update_task():\n    pass",
                }
            ],
            "log_events": [
                {
                    "provider": "elasticsearch",
                    "source": "live",
                    "level": "error",
                    "service": "task-api",
                    "title": "ValidationError on PUT /tasks/{id}",
                    "message": "title cannot be empty",
                    "status_code": "422",
                    "route": "/tasks/{id}",
                    "exception_type": "ValidationError",
                }
            ],
            "pack": {},
            "warnings": [],
        }
    )
    assert "RUNTIME EVIDENCE" in block
    assert "title cannot be empty" in block
    assert "elasticsearch" in block
    header = block.split("[Prism context", 1)[1].split("]", 1)[0]
    assert "logs" in header
    assert "incident" in header
    assert "update_task" in block
    assert "lead with the matching live/memory" in block
    # Logs must appear before primary code evidence so answers lead with the cause.
    assert block.index("RUNTIME EVIDENCE") < block.index("PRIMARY EVIDENCE")


def test_format_context_block_logs_only_still_renders() -> None:
    """Do not drop the whole block when only log cards are present."""
    block = format_context_block(
        {
            "log_events": [
                {
                    "provider": "elasticsearch",
                    "source": "memory",
                    "level": "error",
                    "service": "checkout",
                    "title": "TimeoutError",
                    "message": "payment timed out",
                }
            ],
            "pack": {},
        }
    )
    assert block
    assert "RUNTIME EVIDENCE" in block
    assert "payment timed out" in block
    assert "do not catalog every validation branch" in block.lower() or "equal alternatives" in block


def test_format_context_block_reads_pack_runtime_evidence() -> None:
    block = format_context_block(
        {
            "symbols": [
                {
                    "qualified_name": "foo",
                    "file_path": "a.py",
                    "lines": "1-2",
                }
            ],
            "pack": {
                "runtime_evidence": {
                    "section": "runtime_evidence",
                    "log_events": [
                        {
                            "provider": "splunk",
                            "source": "live",
                            "level": "ERROR",
                            "service": "api",
                            "title": "boom",
                            "message": "null pointer",
                        }
                    ],
                    "evidence_quality": {"strong": 0, "moderate": 0, "weak": 1},
                    "weak_evidence": True,
                }
            },
        }
    )
    assert "RUNTIME EVIDENCE" in block
    assert "null pointer" in block
    assert "weak" in block.lower()
