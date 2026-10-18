from __future__ import annotations

import difflib
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.context.assembler import ContextAssembler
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
        assembler: ContextAssembler | None = None,
        db_session: AsyncSession | None = None,
    ) -> None:
        self._projects = project_repository
        self._sessions = session_repository
        self._query = query_service
        self._memory = memory_service
        self._db = db_session
        self._assembler = assembler or ContextAssembler(
            query_service=query_service,
            memory_service=memory_service,
            work_recall_factory=_work_recall_factory,
        )

    async def resolve_project(
        self,
        user_id: UUID,
        *,
        project_id: UUID | None,
        project_name: str | None,
    ) -> Project:
        if project_id is not None:
            from app.core.access import require_project_access

            project = await self._projects.get_by_id(project_id)
            if project is None:
                raise NotFoundError("Project", str(project_id))
            await require_project_access(user_id, project, self._projects.session)
            return project

        if not project_name:
            raise ValidationError("project_id or project_name is required")

        projects = await self._projects.list_for_user_or_member(user_id, limit=200)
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
        limit: int = 12,
        external_conversation_id: str | None = None,
        provider: str = "chatgpt",
        cache_ttl_seconds: float = 0,
        auto_gate_channels: bool = False,
        fast: bool = False,
    ) -> dict[str, Any]:
        project = await self.resolve_project(
            user_id, project_id=project_id, project_name=project_name
        )

        include_memory, include_work = True, True
        if auto_gate_channels:
            from app.intelligence.query_classify import QueryClass, classify_query

            # A stack-trace/identifier/config lookup is a pure-code question —
            # running the memory and work-item retrieval channels for it burns
            # latency and (when the extras get surfaced) tokens for content
            # that's never relevant to that kind of query. Broader questions
            # keep every channel, same as before this was opt-in.
            narrow_classes = {QueryClass.STACK_TRACE, QueryClass.IDENTIFIER, QueryClass.CONFIG}
            if classify_query(query).query_class in narrow_classes:
                include_memory, include_work = False, False

        cache_key = None
        assembled = None
        if cache_ttl_seconds > 0:
            from app.intelligence.artifact_cache import (
                context_result_key,
                get_cached_context_result,
                set_cached_context_result,
            )

            cache_key = context_result_key(
                str(project.id), project.index_generation, query, limit,
                include_memory=include_memory, include_work=include_work,
            )
            assembled = get_cached_context_result(cache_key, cache_ttl_seconds)

        if assembled is None:
            assembled = await self._assembler.assemble(
                user_id=user_id,
                project_id=project.id,
                query=query,
                limit=limit,
                include_memory=include_memory,
                include_work=include_work,
                db_session=self._db,
                fast=fast,
            )
            if cache_key is not None:
                set_cached_context_result(cache_key, assembled)

        session = await self._sessions.add(
            ChatbotSession(
                user_id=user_id,
                project_id=project.id,
                provider=provider,
                external_conversation_id=external_conversation_id,
                query_text=query,
                retrieved_context=assembled.to_retrieved_context(),
                status="open",
            )
        )
        logger.info(
            "gpt.context.served",
            user_id=str(user_id),
            project_id=str(project.id),
            session_id=str(session.id),
            hit_count=len(assembled.symbols),
            confidence=assembled.confidence,
            memory_count=len(assembled.memories),
            pack_hash=(assembled.retrieval_trace or {}).get("pack_hash"),
            answerable=bool((assembled.answerability or {}).get("answerable")),
            uncovered=((assembled.answerability or {}).get("missing_entities") or [])[:6],
            primary_paths=[
                p.get("file_path")
                for p in ((assembled.pack or {}).get("primary_evidence") or [])[:8]
            ],
        )
        return {
            "session": session,
            "project": project,
            "symbols": assembled.symbols,
            "memories": assembled.memories,
            "work_items": assembled.work_items,
            "log_events": assembled.log_events,
            "warnings": assembled.warnings,
            "confidence": assembled.confidence,
            "query_class": assembled.query_class,
            "pack": assembled.pack,
            "instructions": assembled.instructions,
            "answerability": assembled.answerability,
            "retrieval_trace": assembled.retrieval_trace,
            "mode": assembled.mode,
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
            if hasattr(self._memory, "extract_and_store_facts"):
                await self._memory.extract_and_store_facts(session)
        return session

    async def record_context_feedback(
        self,
        user_id: UUID,
        session_id: UUID,
        file_path: str,
    ) -> None:
        """Capture-only: records which injected file a caller actually opened,
        against the session's stored retrieved_context. Not yet consumed by
        ranking -- this is the signal-capture half of a future feedback loop,
        landed separately from teaching retrieval to use it."""
        session = await self._sessions.get_by_id_for_user(session_id, user_id)
        if session is None:
            raise NotFoundError("ChatbotSession", str(session_id))
        ctx = dict(session.retrieved_context or {})
        opened = list(ctx.get("opened_files") or [])
        if file_path not in opened:
            opened.append(file_path)
        ctx["opened_files"] = opened
        session.retrieved_context = ctx
        await self._sessions.session.flush()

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

    async def get_session(
        self,
        user_id: UUID,
        session_id: UUID,
    ) -> ChatbotSession:
        session = await self._sessions.get_by_id_for_user(session_id, user_id)
        if session is None:
            raise NotFoundError("ChatbotSession", str(session_id))
        return session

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
                if hasattr(self._memory, "extract_and_store_facts"):
                    await self._memory.extract_and_store_facts(session)
            return session

        if body.project_id is None:
            raise ValidationError("session_id or project_id is required")
        project = await self.resolve_project(user_id, project_id=body.project_id, project_name=None)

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
            if hasattr(self._memory, "extract_and_store_facts"):
                await self._memory.extract_and_store_facts(session)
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

    async def remember(
        self,
        user_id: UUID,
        *,
        project_id: UUID,
        text: str,
        provider: str = "mcp",
        file_path: str | None = None,
    ) -> dict[str, Any]:
        """Explicit memory write used by MCP remember tool."""
        if not self._memory or not hasattr(self._memory, "remember_fact"):
            raise ValidationError("Memory service unavailable")
        await self.resolve_project(user_id, project_id=project_id, project_name=None)
        return await self._memory.remember_fact(
            user_id=user_id,
            project_id=project_id,
            text=text,
            provider=provider,
            file_path=file_path,
        )


def _work_recall_factory(session: AsyncSession):
    from app.work.recall.service import WorkRecallService

    return WorkRecallService(session)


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
