"""Build searchable chunks for document/config files (non-structural Tier D)."""

from __future__ import annotations

import json
import re
from typing import Any

from app.intelligence.hashing import chunk_id, sha256_text

DOCUMENT_LANGUAGES = frozenset(
    {
        "markdown",
        "restructuredtext",
        "text",
        "yaml",
        "json",
        "toml",
        "xml",
        "sql",
        "shell",
        "dockerfile",
        "terraform",
        "protobuf",
        "graphql",
        "dotenv",
        "makefile",
        "cmake",
        "gomod",
        "gradle",
        "ini",
        "html",
        "css",
        "vue",
        "svelte",
        "astro",
    }
)

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+)$", re.MULTILINE)
_YAML_KEY_RE = re.compile(r"^([A-Za-z0-9_.-]+)\s*:", re.MULTILINE)
_TOML_SECTION_RE = re.compile(r"^\[([^\]]+)\]", re.MULTILINE)
_SQL_STMT_RE = re.compile(
    r"(?im)^\s*(CREATE|ALTER|DROP|INSERT|UPDATE|DELETE|SELECT)\b"
)


def is_document_language(language: str | None) -> bool:
    return (language or "").lower() in DOCUMENT_LANGUAGES


def build_document_chunks(
    *,
    project_id: str,
    path: str,
    language: str | None,
    source: str,
    source_stream: str | None = None,
    max_chunk_chars: int = 1800,
) -> list[dict[str, Any]]:
    """Split document/config content into typed passages for FTS + embeddings."""
    text = source.replace("\r\n", "\n").replace("\r", "\n")
    if not text.strip():
        return []
    lang = (language or "text").lower()
    sections = _split_document(path, lang, text, max_chunk_chars=max_chunk_chars)
    chunks: list[dict[str, Any]] = []
    for index, section in enumerate(sections):
        body = section["text"].strip()
        if not body:
            continue
        content_hash = sha256_text(body)
        chunks.append(
            {
                "chunk_id": chunk_id(
                    project_id,
                    path,
                    symbol_id_value=None,
                    chunk_index=index,
                    content_hash=content_hash,
                ),
                "file_path": path,
                "symbol_id": None,
                "chunk_index": index,
                "kind": section.get("kind") or "document_section",
                "language": lang,
                "source_stream": source_stream,
                "start_line": section["start_line"],
                "end_line": section["end_line"],
                "content_hash": content_hash,
                "text": body,
                "vector_status": "pending",
            }
        )
    return chunks


def _split_document(
    path: str, language: str, text: str, *, max_chunk_chars: int
) -> list[dict[str, Any]]:
    if language == "markdown":
        return _split_markdown(text, max_chunk_chars=max_chunk_chars)
    if language in {"yaml", "yml"}:
        return _split_keyed(text, _YAML_KEY_RE, kind="config_section", max_chunk_chars=max_chunk_chars)
    if language in {"toml", "ini"}:
        return _split_keyed(text, _TOML_SECTION_RE, kind="config_section", max_chunk_chars=max_chunk_chars)
    if language == "json":
        return _split_json(path, text, max_chunk_chars=max_chunk_chars)
    if language == "sql":
        return _split_keyed(text, _SQL_STMT_RE, kind="sql_statement", max_chunk_chars=max_chunk_chars)
    if language in {"dotenv", "shell", "dockerfile", "makefile", "terraform", "protobuf", "graphql", "xml", "text", "restructuredtext", "cmake"}:
        return _split_windows(text, max_chunk_chars=max_chunk_chars, kind="document_section")
    return _split_windows(text, max_chunk_chars=max_chunk_chars, kind="document_section")


def _split_markdown(text: str, *, max_chunk_chars: int) -> list[dict[str, Any]]:
    matches = list(_HEADING_RE.finditer(text))
    if not matches:
        return _split_windows(text, max_chunk_chars=max_chunk_chars, kind="document_section")
    sections: list[dict[str, Any]] = []
    for i, match in enumerate(matches):
        start = match.start()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body = text[start:end].strip()
        if not body:
            continue
        start_line = text.count("\n", 0, start) + 1
        end_line = text.count("\n", 0, end) + 1
        for part_start in range(0, len(body), max_chunk_chars):
            part = body[part_start : part_start + max_chunk_chars]
            sections.append(
                {
                    "kind": "markdown_section",
                    "text": part,
                    "start_line": start_line,
                    "end_line": end_line,
                }
            )
    return sections or _split_windows(text, max_chunk_chars=max_chunk_chars, kind="document_section")


def _split_keyed(
    text: str,
    pattern: re.Pattern[str],
    *,
    kind: str,
    max_chunk_chars: int,
) -> list[dict[str, Any]]:
    matches = list(pattern.finditer(text))
    if not matches:
        return _split_windows(text, max_chunk_chars=max_chunk_chars, kind=kind)
    sections: list[dict[str, Any]] = []
    for i, match in enumerate(matches):
        start = match.start()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body = text[start:end].strip()
        if not body:
            continue
        start_line = text.count("\n", 0, start) + 1
        end_line = text.count("\n", 0, end) + 1
        for part_start in range(0, len(body), max_chunk_chars):
            part = body[part_start : part_start + max_chunk_chars]
            sections.append(
                {
                    "kind": kind,
                    "text": part,
                    "start_line": start_line,
                    "end_line": end_line,
                }
            )
    return sections


def _split_json(path: str, text: str, *, max_chunk_chars: int) -> list[dict[str, Any]]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return _split_windows(text, max_chunk_chars=max_chunk_chars, kind="config_section")
    if isinstance(data, dict) and data:
        sections: list[dict[str, Any]] = []
        for key, value in list(data.items())[:40]:
            body = f"{key}: {json.dumps(value, ensure_ascii=False)[:max_chunk_chars]}"
            sections.append(
                {
                    "kind": "config_key",
                    "text": body,
                    "start_line": 1,
                    "end_line": max(1, text.count("\n") + 1),
                }
            )
        return sections
    return _split_windows(text, max_chunk_chars=max_chunk_chars, kind="config_section")


def _split_windows(text: str, *, max_chunk_chars: int, kind: str) -> list[dict[str, Any]]:
    lines = text.split("\n")
    sections: list[dict[str, Any]] = []
    buf: list[str] = []
    start_line = 1
    char_count = 0
    for idx, line in enumerate(lines, start=1):
        if not buf:
            start_line = idx
        buf.append(line)
        char_count += len(line) + 1
        if char_count >= max_chunk_chars:
            body = "\n".join(buf).strip()
            if body:
                sections.append(
                    {
                        "kind": kind,
                        "text": body,
                        "start_line": start_line,
                        "end_line": idx,
                    }
                )
            buf = []
            char_count = 0
    if buf:
        body = "\n".join(buf).strip()
        if body:
            sections.append(
                {
                    "kind": kind,
                    "text": body,
                    "start_line": start_line,
                    "end_line": len(lines),
                }
            )
    return sections
