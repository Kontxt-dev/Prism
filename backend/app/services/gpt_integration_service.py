from __future__ import annotations

import difflib
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.context.assembler import ContextAssembler
from app.context.prompt_formatter import format_context_block
from app.control.orchestrator import compose_from_assembler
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
        limit: int = 12,
        external_conversation_id: str | None = None,
        provider: str = "chatgpt",
    ) -> dict[str, Any]:
        project = await self.resolve_project(
            user_id, project_id=project_id, project_name=project_name
        )
        llm = None
        try:
            from app.infrastructure.llm_gateway import get_llm_gateway

            llm = get_llm_gateway()
        except Exception:  # noqa: BLE001 — optional LLM for triage/spec
            llm = None

        assembled, contract = await compose_from_assembler(
            assembler=self._assembler,
            user_id=user_id,
            project_id=project.id,
            query=query,
            limit=limit,
            db_session=self._db,
            llm=llm,
            project_name=project.name,
            provider=provider,
            query_service=self._query,
        )

        retrieved = assembled.to_retrieved_context()
        formatted = contract.get("formatted_prompt") or format_context_block(
            project_name=project.name,
            symbols=assembled.symbols,
            memories=assembled.memories,
            work_items=assembled.work_items,
            warnings=assembled.warnings,
            confidence=assembled.confidence,
            query_class=assembled.query_class,
            pack=assembled.pack,
            answerability=assembled.answerability,
            instructions=assembled.instructions,
        )
        retrieved["intent"] = contract.get("intent")
        retrieved["contract_kind"] = contract.get("contract_kind")
        retrieved["spec"] = contract.get("spec")
        retrieved["needs_grill"] = contract.get("needs_grill")
        retrieved["control_confidence"] = contract.get("confidence")
        retrieved["contract_profile"] = contract.get("contract_profile")
        retrieved["create_count"] = contract.get("create_count")
        retrieved["architect_llm_ms"] = contract.get("architect_llm_ms")
        retrieved["architect_source"] = contract.get("architect_source")
        retrieved["validation_repairs"] = contract.get("validation_repairs")
        retrieved["cache_hit"] = contract.get("cache_hit")
        retrieved["pack_hash"] = contract.get("pack_hash")
        retrieved["formatted_prompt"] = formatted
        retrieved["needs_create"] = contract.get("needs_create")
        retrieved["uncovered"] = contract.get("uncovered")
        retrieved["twin"] = contract.get("twin")
        retrieved["change_set"] = contract.get("change_set")
        retrieved["anchors"] = contract.get("anchors")

        session = await self._sessions.add(
            ChatbotSession(
                user_id=user_id,
                project_id=project.id,
                provider=provider,
                external_conversation_id=external_conversation_id,
                query_text=query,
                retrieved_context=retrieved,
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
            contract_kind=contract.get("contract_kind"),
            intent_kind=(contract.get("intent") or {}).get("kind"),
            retrieval_mode=contract.get("retrieval_mode"),
            contract_profile=contract.get("contract_profile"),
            create_count=int(contract.get("create_count") or 0),
            architect_llm_ms=int(contract.get("architect_llm_ms") or 0),
            cache_hit=bool(contract.get("cache_hit")),
            validation_repairs=int(contract.get("validation_repairs") or 0),
            twin_kind=(contract.get("twin") or {}).get("kind"),
            change_set_count=(contract.get("change_set") or {}).get("count"),
        )
        warnings = list(assembled.warnings or [])
        warnings.extend(contract.get("grounding_warnings") or [])
        return {
            "session": session,
            "project": project,
            "symbols": assembled.symbols,
            "memories": assembled.memories,
            "work_items": assembled.work_items,
            "warnings": warnings,
            "confidence": float(contract.get("confidence") or assembled.confidence),
            "query_class": assembled.query_class,
            "pack": assembled.pack,
            "instructions": assembled.instructions,
            "answerability": assembled.answerability,
            "retrieval_trace": assembled.retrieval_trace,
            "formatted_prompt": formatted,
            "intent": contract.get("intent"),
            "spec": contract.get("spec"),
            "anchors": contract.get("anchors"),
            "contract_kind": contract.get("contract_kind"),
            "needs_grill": contract.get("needs_grill"),
            "grill_questions": contract.get("grill_questions") or [],
            "contract_profile": contract.get("contract_profile"),
            "cache_hit": bool(contract.get("cache_hit")),
            "create_count": int(contract.get("create_count") or 0),
            "architect_llm_ms": int(contract.get("architect_llm_ms") or 0),
            "architect_source": contract.get("architect_source"),
            "validation_repairs": int(contract.get("validation_repairs") or 0),
            "needs_create": bool(contract.get("needs_create")),
            "uncovered": bool(contract.get("uncovered")),
            "pack_hash": contract.get("pack_hash"),
        }

    async def complete_session(
        self,
        user_id: UUID,
        session_id: UUID,
        response_summary: str,
        *,
        decisions: list[str] | None = None,
    ) -> ChatbotSession:
        session = await self._sessions.get_by_id_for_user(session_id, user_id)
        if session is None:
            raise NotFoundError("ChatbotSession", str(session_id))
        summary = response_summary
        if decisions:
            summary = (summary + "\nDecisions: " + "; ".join(decisions[:12])).strip()
        session.response_summary = summary
        session.status = "completed"
        session.completed_at = datetime.now(UTC)
        session.sync_method = "auto"
        # SpecStory: stash decisions on retrieved_context for memory extractors
        ctx = dict(session.retrieved_context or {})
        if decisions:
            ctx["decisions"] = list(decisions)[:20]
        if contract_bits := ctx.get("intent"):
            ctx.setdefault("intent", contract_bits)
        session.retrieved_context = ctx
        await self._sessions.session.flush()
        logger.info(
            "gpt.session.completed",
            user_id=str(user_id),
            session_id=str(session_id),
            sync_method="auto",
            decision_count=len(decisions or []),
        )
        if self._memory:
            await self._memory.index_session(session)
            if hasattr(self._memory, "extract_and_store_facts"):
                await self._memory.extract_and_store_facts(session)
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
        project = await self._projects.get_by_id_for_user(project_id, user_id)
        if project is None:
            raise NotFoundError("Project", str(project_id))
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
