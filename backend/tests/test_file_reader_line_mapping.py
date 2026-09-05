"""Chunk-to-line mapping — citations are only worth anything if these are right."""

from __future__ import annotations

from app.intelligence.file_reader import (
    _lines_from_chunks,
    build_file_read,
    read_evidence_symbols,
    strip_chunk_header,
)

# The shape the indexer writes: a Key: preamble, then the code. The Docstring
# value wraps onto indented continuation lines.
CLASS_CHUNK_TEXT = "\n".join(
    [
        "File: src/flask/sansio/scaffold.py",
        "Symbol: Scaffold",
        "Kind: class",
        "Signature: class Scaffold:",
        "Docstring: Common behavior shared between Flask and Blueprint.",
        "    :param import_name: The import name of the module.",
        "    :param static_folder: The folder with static files.",
        "class Scaffold:",
        "    def _method_route(",
        "        self,",
        "    ) -> t.Callable:",
    ]
)


def test_strip_chunk_header_drops_wrapped_field_values():
    body = strip_chunk_header(CLASS_CHUNK_TEXT)
    assert body.split("\n")[0] == "class Scaffold:"
    assert ":param import_name:" not in body


def test_multiline_docstring_does_not_shift_line_numbers():
    chunk = {
        "kind": "symbol_body_part",
        "start_line": 100,
        "end_line": 103,
        "text": CLASS_CHUNK_TEXT,
    }
    numbered = _lines_from_chunks([chunk])
    assert numbered[100] == "class Scaffold:"
    assert numbered[101] == "    def _method_route("
    assert numbered[103] == "    ) -> t.Callable:"


def test_leftover_header_lines_are_trimmed_from_the_front_not_the_back():
    """Excess body lines are an un-stripped prefix, so the code is the tail."""
    chunk = {
        "kind": "symbol_body",
        "start_line": 10,
        "end_line": 12,
        "text": "Weird: preamble\n  still preamble\nreal one\nreal two\nreal three",
    }
    numbered = _lines_from_chunks([chunk])
    assert [numbered[n] for n in (10, 11, 12)] == ["real one", "real two", "real three"]


def test_a_wide_chunk_does_not_shadow_a_precise_one():
    wide = {
        "kind": "symbol_body_part",
        "start_line": 1,
        "end_line": 6,
        "text": "a\nb\nc\nd\ne\nf",
    }
    precise = {
        "kind": "symbol_body",
        "start_line": 3,
        "end_line": 4,
        "text": "REAL three\nREAL four",
    }
    numbered = _lines_from_chunks([wide, precise])
    assert numbered[3] == "REAL three"
    assert numbered[4] == "REAL four"
    assert numbered[1] == "a"


def test_file_overview_chunks_never_contribute_lines():
    chunks = [
        {"kind": "file_overview", "start_line": 1, "end_line": 2, "text": "summary\nblurb"},
        {"kind": "symbol_body", "start_line": 1, "end_line": 2, "text": "code one\ncode two"},
    ]
    assert _lines_from_chunks(chunks)[1] == "code one"


def test_evidence_rows_carry_the_corrected_line_numbers():
    result = build_file_read(
        path="src/flask/sansio/scaffold.py",
        chunks=[
            {
                "kind": "symbol_body_part",
                "start_line": 100,
                "end_line": 103,
                "text": CLASS_CHUNK_TEXT,
            }
        ],
        symbol_rows=[],
        start_line=100,
        end_line=103,
    )
    assert result.kind == "content"
    rows = read_evidence_symbols(result)
    assert len(rows) == 1
    assert rows[0]["lines"] == "100-103"
    assert rows[0]["code"].startswith("class Scaffold:")
    assert ":param import_name:" not in rows[0]["code"]
