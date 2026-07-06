"""F19 — Relevant file retriever.

Scores project files against a natural-language task description using
token overlap (TF-IDF-lite). Fast, zero external dependencies.

For a prod deployment with embeddings, swap the scorer with a Qdrant
cosine-similarity lookup — the interface stays the same.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.project_repository import ProjectFileRepository

_STOP = {
    "a", "an", "the", "is", "it", "to", "of", "and", "or", "in",
    "for", "on", "with", "as", "at", "by", "this", "that", "from",
}


@dataclass
class ScoredFile:
    path: str
    language: str | None
    summary: str | None
    score: float


def _tokenize(text: str) -> list[str]:
    tokens = re.findall(r"[a-zA-Z0-9_]+", text.lower())
    return [t for t in tokens if t not in _STOP and len(t) > 1]


def _path_tokens(path: str) -> list[str]:
    parts = re.split(r"[/\\._\-]", path)
    return [p.lower() for p in parts if len(p) > 1]


def _score_file(query_tokens: set[str], path: str, language: str | None, summary: str | None) -> float:
    path_tokens = set(_path_tokens(path))
    summary_tokens = set(_tokenize(summary or ""))

    path_overlap = len(query_tokens & path_tokens) * 2.0
    summary_overlap = len(query_tokens & summary_tokens) * 1.0

    # Language bonus if task mentions it
    lang_bonus = 0.0
    if language and language.lower() in query_tokens:
        lang_bonus = 0.5

    return path_overlap + summary_overlap + lang_bonus


async def find_relevant_files(
    project_id: UUID,
    task: str,
    session: AsyncSession,
    limit: int = 15,
) -> list[ScoredFile]:
    """Return files most relevant to `task` from a project."""
    file_repo = ProjectFileRepository(session)
    all_files = await file_repo.list_for_project(project_id, limit=2000)

    if not all_files:
        return []

    query_tokens = set(_tokenize(task))
    if not query_tokens:
        return [
            ScoredFile(
                path=f.path,
                language=f.language,
                summary=f.summary,
                score=0.0,
            )
            for f in all_files[:limit]
        ]

    scored = [
        ScoredFile(
            path=f.path,
            language=f.language,
            summary=f.summary,
            score=_score_file(query_tokens, f.path, f.language, f.summary),
        )
        for f in all_files
    ]

    scored.sort(key=lambda x: x.score, reverse=True)
    return scored[:limit]
