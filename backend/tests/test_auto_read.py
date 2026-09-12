"""Assembler auto-read: skip tickets, outline retry, no 1200-cut, char budget."""

from __future__ import annotations

from uuid import uuid4

from app.context.assembler import ContextAssembler, _compact_symbol, _hit_is_non_code
from app.intelligence.file_reader import FileReadResult, SymbolEntry


class RecordingAssembler(ContextAssembler):
    def __init__(self):
        self.reads: list[dict] = []
        self._query = None  # type: ignore[assignment]
        self._memory = None
        self._work_recall_factory = None
        self._bodies = {
            "app/a.py": FileReadResult(
                kind="content",
                path="app/a.py",
                start_line=1,
                end_line=3,
                lines=[(1, "def a():"), (2, "    return 1"), (3, "")],
            ),
            "app/b.py": FileReadResult(
                kind="content",
                path="app/b.py",
                start_line=1,
                end_line=3,
                lines=[(1, "def b():"), (2, "    return 2"), (3, "")],
            ),
            "app/big.py": FileReadResult(
                kind="outline",
                path="app/big.py",
                symbols=[SymbolEntry(name="run", kind="function", start_line=10, end_line=40)],
            ),
        }
        self._content_after_outline = FileReadResult(
            kind="content",
            path="app/big.py",
            matched_symbol="run",
            start_line=10,
            end_line=12,
            lines=[(10, "def run():"), (11, "    return 3"), (12, "")],
        )

        self._big_reads = 0

    def read_file(self, project_id, *, path, symbol=None, start_line=None, end_line=None, overlay_project_id=None):
        self.reads.append(
            {
                "path": path,
                "symbol": symbol,
                "start_line": start_line,
                "end_line": end_line,
            }
        )
        if path == "app/big.py":
            self._big_reads += 1
            if self._big_reads == 1:
                return self._bodies["app/big.py"]
            return self._content_after_outline
        return self._bodies[path]


def test_skip_ticket_hits():
    assert _hit_is_non_code({"kind": "ticket", "file_path": "KAN-1"}) is True
    assert _hit_is_non_code({"kind": "function", "file_path": "jira-ticket"}) is True
    assert _hit_is_non_code({"kind": "function", "file_path": "notion-page"}) is True
    assert _hit_is_non_code({"kind": "function", "file_path": "app/a.py"}) is False


def test_outline_triggers_second_read_with_symbol():
    asm = RecordingAssembler()
    hits = [
        {
            "file_path": "app/big.py",
            "kind": "function",
            "qualified_name": "run",
            "name": "run",
            "start_line": 10,
            "end_line": 40,
            "chunk_text": "def run",
        }
    ]
    merged, paths = asm._auto_read_top_spans(uuid4(), hits)
    assert paths == ["app/big.py"]
    assert any(r["path"] == "app/big.py" and r["symbol"] == "run" for r in asm.reads)
    assert any("read_file" in (h.get("match_channels") or []) for h in merged)


def test_compact_does_not_cut_read_file_rows():
    body = "x" * 5000
    row = _compact_symbol(
        {
            "file_path": "app/a.py",
            "qualified_name": "a",
            "start_line": 1,
            "end_line": 80,
            "chunk_text": body,
            "match_channels": ["read_file"],
            "kind": "file_read",
        }
    )
    assert row["code"] == body
    cut = _compact_symbol(
        {
            "file_path": "app/a.py",
            "qualified_name": "a",
            "start_line": 1,
            "end_line": 80,
            "chunk_text": body,
            "match_channels": ["dense"],
            "kind": "function",
        }
    )
    assert len(cut["code"]) == 1200


def test_char_budget_stops_extra_files(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "chat_auto_read_top_n", 4)
    monkeypatch.setattr(settings, "chat_auto_read_max_chars", 5000)
    asm = RecordingAssembler()
    pad = "y" * 4500
    asm._bodies["app/a.py"] = FileReadResult(
        kind="content",
        path="app/a.py",
        start_line=1,
        end_line=2,
        lines=[(1, f"def a():"), (2, f"    return '{pad}'")],
    )
    asm._bodies["app/b.py"] = FileReadResult(
        kind="content",
        path="app/b.py",
        start_line=1,
        end_line=2,
        lines=[(1, "def b():"), (2, f"    return '{pad}'")],
    )
    hits = [
        {
            "file_path": "app/a.py",
            "kind": "function",
            "name": "a",
            "start_line": 1,
            "end_line": 2,
            "chunk_text": "def a",
        },
        {
            "file_path": "app/b.py",
            "kind": "function",
            "name": "b",
            "start_line": 1,
            "end_line": 2,
            "chunk_text": "def b",
        },
    ]
    _merged, paths = asm._auto_read_top_spans(uuid4(), hits)
    assert paths == ["app/a.py"]
    assert "app/b.py" not in paths
