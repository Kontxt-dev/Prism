from __future__ import annotations

import difflib
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from app.core.exceptions import NotFoundError, ValidationError
from app.core.logging import get_logger
from app.db.models.chatbot_session import ChatbotSession
from app.db.models.project import Project
from app.intelligence.services import QueryService
from app.repositories.chatbot_session_repository import ChatbotSessionRepository
from app.repositories.project_repository import ProjectRepository
from app.schemas.gpt import GPTManualCompleteRequest
from app.services.chat_memory_service import ChatMemoryService

logger = get_logger(__name__)

_MATCH_THRESHOLD = 0.6


class GPTIntegrationService:
    def __init__(
        self,
        *,
        project_repository: ProjectRepository,
        session_repository: ChatbotSessionRepository,
        query_service: QueryService,
        memory_service: ChatMemoryService | None = None,
    ) -> None:
        self._projects = project_repository
        self._sessions = session_repository
        self._query = query_service
        self._memory = memory_service

    async def resolve_project(
        self,
        user_id: UUID,
        *,
        project_id: UUID | None,
        project_name: str | None,
    ) -> Project:
        if project_id is not None:
            project = await self._projects.get_by_id_for_user(project_id, user_id)
            if project is None:
                raise NotFoundError("Project", str(project_id))
            return project

        if not project_name:
            raise ValidationError("project_id or project_name is required")

        projects = await self._projects.list_for_user(user_id, limit=200)
        match = _best_name_match(project_name, projects)
        if match is None:
            raise NotFoundError("Project", project_name)
        return match

    async def get_context(
        self,
        user_id: UUID,
        *,
        project_id: UUID | None,
        project_name: str | None,
        query: str,
        limit: int = 8,
        external_conversation_id: str | None = None,
        provider: str = "chatgpt",
    ) -> dict[str, Any]:
        project = await self.resolve_project(
            user_id, project_id=project_id, project_name=project_name
        )
        hits = await self._query.search(project.id, query, limit=limit, mode="hybrid")
        symbols = [_compact_symbol(hit) for hit in hits]

        session = await self._sessions.add(
            ChatbotSession(
                user_id=user_id,
                project_id=project.id,
                provider=provider,
                external_conversation_id=external_conversation_id,
                query_text=query,
                retrieved_context={"symbols": symbols},
                status="open",
            )
        )
        logger.info(
            "gpt.context.served",
            user_id=str(user_id),
            project_id=str(project.id),
            session_id=str(session.id),
            hit_count=len(symbols),
        )
        return {
            "session": session,
            "project": project,
            "symbols": symbols,
        }

    async def complete_session(
        self,
        user_id: UUID,
        session_id: UUID,
        response_summary: str,
    ) -> ChatbotSession:
        session = await self._sessions.get_by_id_for_user(session_id, user_id)
        if session is None:
            raise NotFoundError("ChatbotSession", str(session_id))
        session.response_summary = response_summary
        session.status = "completed"
        session.completed_at = datetime.now(UTC)
        session.sync_method = "auto"
        await self._sessions.session.flush()
        logger.info(
            "gpt.session.completed",
            user_id=str(user_id),
            session_id=str(session_id),
            sync_method="auto",
        )
        if self._memory:
            await self._memory.index_session(session)
        return session

    async def list_sessions(
        self,
        user_id: UUID,
        *,
        status: str | None = None,
        limit: int = 20,
    ) -> list[ChatbotSession]:
        return await self._sessions.list_by_status_for_user(user_id, status=status, limit=limit)

    async def search_sessions(
        self,
        user_id: UUID,
        *,
        status: str | None = None,
        provider: str | None = None,
        project_id: UUID | None = None,
        q: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[ChatbotSession], int]:
        items = await self._sessions.search_for_user(
            user_id,
            status=status,
            provider=provider,
            project_id=project_id,
            q=q,
            limit=limit,
            offset=offset,
        )
        total = await self._sessions.count_for_user(
            user_id, status=status, provider=provider, project_id=project_id, q=q
        )
        return items, total

    async def manual_complete(
        self,
        user_id: UUID,
        body: GPTManualCompleteRequest,
    ) -> ChatbotSession:
        if body.session_id is not None:
            session = await self._sessions.get_by_id_for_user(body.session_id, user_id)
            if session is None:
                raise NotFoundError("ChatbotSession", str(body.session_id))
            session.response_summary = body.response_summary
            session.status = "completed"
            session.completed_at = datetime.now(UTC)
            session.sync_method = "manual"
            await self._sessions.session.flush()
            logger.info(
                "gpt.session.completed",
                user_id=str(user_id),
                session_id=str(session.id),
                sync_method="manual",
            )
            if self._memory:
                await self._memory.index_session(session)
            return session

        if body.project_id is None:
            raise ValidationError("session_id or project_id is required")
        project = await self._projects.get_by_id_for_user(body.project_id, user_id)
        if project is None:
            raise NotFoundError("Project", str(body.project_id))

        now = datetime.now(UTC)
        session = await self._sessions.add(
            ChatbotSession(
                user_id=user_id,
                project_id=project.id,
                query_text=body.query_text or "",
                retrieved_context={},
                response_summary=body.response_summary,
                status="completed",
                completed_at=now,
                sync_method="manual",
            )
        )
        logger.info(
            "gpt.session.completed",
            user_id=str(user_id),
            session_id=str(session.id),
            sync_method="manual",
            standalone=True,
        )
        if self._memory:
            await self._memory.index_session(session)
        return session

    async def search_chat_memory(
        self,
        user_id: UUID,
        *,
        project_id: UUID,
        query: str,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        if not self._memory:
            return []
        return await self._memory.search(
            user_id=user_id, project_id=project_id, query=query, limit=limit
        )


_MAX_CODE_CHARS_IN_CONTEXT = 1200


def _compact_symbol(hit: dict[str, Any]) -> dict[str, Any]:
    # Semantic search can surface "code_chunk" hits (raw code slices from the
    # vector store, not parsed symbols) which legitimately have no
    # qualified_name — fall back to the file path so these still render
    # sensibly in the extension's injected context block instead of crashing
    # GPTContextSymbol's required-string validation.
    qualified_name = hit.get("qualified_name") or hit.get("file_path") or "unknown"
    start_line = hit.get("start_line")
    end_line = hit.get("end_line")
    lines = f"{start_line}-{end_line}" if start_line is not None and end_line is not None else "?"
    # Prefer chunk_text (real multi-line source, preserves formatting) over
    # body_snippet (whitespace-collapsed to one line at parse time) — both are
    # real code, chunk_text is just more readable when available. Without
    # this, the chatbot only ever sees a name and a line range, never the
    # code itself, and has to guess at what the symbol actually does.
    code = hit.get("chunk_text") or hit.get("body_snippet")
    if code:
        code = code[:_MAX_CODE_CHARS_IN_CONTEXT]
    return {
        "qualified_name": qualified_name,
        "file_path": hit["file_path"],
        "lines": lines,
        "signature": hit.get("signature"),
        "summary": (hit.get("summary") or "")[:200] or None,
        "code": code,
    }


def _best_name_match(query: str, projects: list[Project]) -> Project | None:
    if not projects:
        return None

    normalized_query = query.strip().lower()

    for project in projects:
        if project.name.strip().lower() == normalized_query:
            return project

    substring_matches = [p for p in projects if normalized_query in p.name.strip().lower()]
    if len(substring_matches) == 1:
        return substring_matches[0]

    best_project: Project | None = None
    best_ratio = 0.0
    for project in projects:
        ratio = difflib.SequenceMatcher(
            None, normalized_query, project.name.strip().lower()
        ).ratio()
        if ratio > best_ratio:
            best_ratio = ratio
            best_project = project

    if best_project is not None and best_ratio >= _MATCH_THRESHOLD:
        return best_project
    return None
