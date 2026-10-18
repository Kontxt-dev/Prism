"""Log stack → code index seeding (two-hop observability grounding)."""

from __future__ import annotations

from uuid import uuid4

from app.work.recall.log_code_seed import (
    SEED_CHANNEL,
    extract_paths_from_log_hits,
    seed_code_hits_from_logs,
)


def test_extract_paths_from_top_file_and_stack() -> None:
    hits = [
        {
            "kind": "log",
            "file_path": "elasticsearch-log",
            "qualified_name": "TimeoutError in checkout",
            "chunk_text": (
                'Message: boom\nStack:\n  File "app/payments/charge.py", line 42, in charge\n'
                "    raise TimeoutError()"
            ),
            "metadata": {
                "top_file": "app/payments/charge.py",
                "stack_preview": 'File "app/payments/charge.py", line 42',
            },
        }
    ]
    paths = extract_paths_from_log_hits(hits)
    assert "app/payments/charge.py" in paths
    assert "elasticsearch-log" not in paths


def test_seed_code_hits_from_logs_uses_search_paths() -> None:
    class _Repo:
        def search_paths(self, project_id, *, query, path_hints=None, limit=20):
            assert path_hints
            assert "pay.py" in path_hints or any("pay.py" in p for p in path_hints)
            return [
                {
                    "symbol_id": "sym:pay:charge",
                    "name": "charge",
                    "kind": "function",
                    "qualified_name": "pay.charge",
                    "file_path": "app/pay.py",
                    "start_line": 10,
                    "end_line": 40,
                    "body_snippet": "def charge():\n    pass\n",
                    "score": 1.0,
                }
            ]

    hits, trace = seed_code_hits_from_logs(
        uuid4(),
        [
            {
                "kind": "log",
                "metadata": {"top_file": "pay.py"},
                "chunk_text": "Message: fail",
            }
        ],
        intelligence_repo=_Repo(),
    )
    assert len(hits) == 1
    assert hits[0]["file_path"] == "app/pay.py"
    assert SEED_CHANNEL in hits[0]["match_channels"]
    assert trace["hits_added"] == 1
    assert "app/pay.py" in trace["paths_resolved"]


def test_seed_empty_when_no_paths() -> None:
    class _EmptyRepo:
        def search_paths(self, *args, **kwargs):
            return []

    hits, trace = seed_code_hits_from_logs(
        uuid4(),
        [{"kind": "log", "metadata": {}, "chunk_text": "Message: plain"}],
        intelligence_repo=_EmptyRepo(),
    )
    assert hits == []
    assert trace["hits_added"] == 0
    assert trace["paths_extracted"] == []
