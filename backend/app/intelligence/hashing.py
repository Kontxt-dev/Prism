from __future__ import annotations

import hashlib


def normalize_newlines(data: bytes) -> bytes:
    if b"\r" not in data:
        return data
    return data.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
from dataclasses import dataclass


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return sha256_hex(text.encode("utf-8"))


def symbol_id(project_id: str, file_path: str, qualified_name: str, signature_hash: str) -> str:
    payload = f"{project_id}|{file_path}|{qualified_name}|{signature_hash}"
    return sha256_text(payload)


def edge_id(from_symbol_id: str, to_symbol_id: str, edge_type: str) -> str:
    return sha256_text(f"{from_symbol_id}|{to_symbol_id}|{edge_type}")


def file_id(project_id: str, normalized_path: str) -> str:
    return sha256_text(f"{project_id}|{normalized_path}")


def chunk_id(
    project_id: str,
    file_path: str,
    *,
    symbol_id_value: str | None,
    chunk_index: int,
    content_hash: str,
) -> str:
    payload = (
        f"{project_id}|{file_path}|{symbol_id_value or ''}|{chunk_index}|{content_hash}"
    )
    return sha256_text(payload)


@dataclass(frozen=True)
class MerkleNode:
    path: str
    hash: str
    is_file: bool


def build_merkle_root(file_hashes: dict[str, str]) -> str:
    if not file_hashes:
        return sha256_text("")

    items = sorted(file_hashes.items())
    level = [sha256_text(f"{path}:{digest}") for path, digest in items]

    while len(level) > 1:
        next_level: list[str] = []
        for i in range(0, len(level), 2):
            left = level[i]
            right = level[i + 1] if i + 1 < len(level) else left
            next_level.append(sha256_text(f"{left}{right}"))
        level = next_level

    return level[0]
