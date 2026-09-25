from __future__ import annotations

import asyncio
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.context.assembler import ContextAssembler
from app.intelligence.dependencies import get_intelligence_repository
from app.intelligence.services import QueryService
from app.repositories.oauth_connection_repository import OAuthConnectionRepository
from app.work.permissions import PermissionFilter
from app.work.recall.anchor import AnchorResolver
from app.work.recall.expander import ContextExpander

_QUERY_BODY_CHARS = 600
# Strong refs to code-target retrievals still running after their request
# returned (see code_budget_seconds); the event loop only keeps weak ones.
_BACKGROUND: set[asyncio.Task] = set()


class JiraLiveSnapshotService:
    """Jira "Inspect context" retrieval, isolated from `WorkRecallService`.

    Mirrors the GPT/ChatGPT connector's own retrieval: the ticket text is run
    through `ContextAssembler` — the same live search/expansion/answerability
    pipeline `GPTIntegrationService.get_context()` uses — instead of replaying
    stale `ContextRelation` rows. This class is only ever called from the Jira
    "Inspect context" route (`backend/app/api/routes/work.py`); nothing in the
    GPT/ChatGPT path (`app/context/assembler.py`, `app/services/gpt_integration_service.py`)
    references it, so it cannot affect GPT's behavior or latency.
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._anchor = AnchorResolver(session)
        self._expander = ContextExpander(session)
        self._permissions = PermissionFilter()
        self._oauth = OAuthConnectionRepository(session)
        self._query_service = QueryService(get_intelligence_repository())
        self._assembler = ContextAssembler(query_service=self._query_service)

    async def build_snapshot(
        self,
        project_id: UUID,
        *,
        user_id: str,
        work_key: str | None = None,
        message: str | None = None,
        fast: bool = False,
        code_cache_ttl_seconds: float = 0,
        index_generation: int | None = None,
        code_budget_seconds: float | None = None,
    ) -> dict[str, Any]:
        """``fast`` runs the code-target retrieval without LLM round-trips (see
        ``ContextAssembler.assemble``). With ``code_cache_ttl_seconds`` > 0 the
        code targets -- the only expensive part -- are cached per (project,
        index generation, viewer, ticket-derived query text): an edited ticket
        or a reindex yields a new key. The ticket itself, its expansion and
        permission filtering are always recomputed live.

        ``code_budget_seconds`` (needs the cache) caps how long a cache miss
        waits for code targets; past it the snapshot has none and
        ``code_targets_pending`` is True while they finish in the background."""
        viewer_jira_account_id = await self._viewer_jira_account_id(UUID(user_id))
        entity, _ = await self._anchor.resolve(
            project_id,
            work_key=work_key,
            message=message,
            viewer_jira_account_id=viewer_jira_account_id,
        )
        self._permissions.assert_can_view(
            entity, user_id=viewer_jira_account_id or user_id
        )

        work_context = await self._expander.expand_work(entity)
        work_context["comments"] = self._permissions.filter_entities(
            work_context.get("comments") or [],
            user_id=viewer_jira_account_id or user_id,
        )
        work_context["epics"] = self._permissions.filter_entities(
            work_context.get("epics") or [],
            user_id=viewer_jira_account_id or user_id,
        )
        work_context["siblings"] = self._permissions.filter_entities(
            work_context.get("siblings") or [],
            user_id=viewer_jira_account_id or user_id,
        )

        derived = work_context.get("derived") or {}
        metadata = entity.metadata_json or {}

        query_text = self._build_query(entity, derived)
        code_targets: list[dict[str, Any]] = []
        overall_confidence = 0.0
        code_targets_pending = False
        if query_text:
            cache_key = None
            cached = None
            if code_cache_ttl_seconds > 0 and index_generation is not None:
                from app.intelligence.artifact_cache import (
                    context_result_key,
                    get_cached_context_result,
                )

                cache_key = context_result_key(
                    str(project_id),
                    index_generation,
                    f"ticket-code-targets:{user_id}:{int(fast)}:{query_text}",
                    12,
                    include_memory=False,
                    include_work=False,
                )
                cached = get_cached_context_result(cache_key, code_cache_ttl_seconds)
            if cached is not None:
                code_targets, overall_confidence = cached
                code_targets = [dict(t) for t in code_targets]
            elif code_budget_seconds and cache_key is not None:
                # Over budget -> answer with the ticket alone and let the
                # retrieval finish in the background, so the next lookup of
                # this ticket is a cache hit. It gets its own DB session: the
                # request's session closes when the response is sent.
                task = asyncio.ensure_future(
                    self._code_targets(project_id, user_id, query_text, fast, cache_key, own_session=True)
                )
                _BACKGROUND.add(task)
                task.add_done_callback(_BACKGROUND.discard)
                try:
                    code_targets, overall_confidence = await asyncio.wait_for(
                        asyncio.shield(task), code_budget_seconds
                    )
                except asyncio.TimeoutError:
                    code_targets_pending = True
            else:
                code_targets, overall_confidence = await self._code_targets(
                    project_id, user_id, query_text, fast, cache_key, own_session=False
                )

        timeline = work_context.get("timeline") or []
        timeline_payload = [
            {
                "event_type": ev.event_type,
                "occurred_at": ev.occurred_at.isoformat() if ev.occurred_at else None,
                "payload": ev.payload_json,
            }
            for ev in timeline
        ]

        return {
            "project_id": str(project_id),
            "work_key": metadata.get("issue_key") or entity.external_id,
            "work_context": {
                "title": entity.title,
                "status": entity.status,
                "body_raw": entity.body_raw,
                "external_url": entity.external_url,
                "requirements": derived.get("requirements") or [],
                "decisions": derived.get("decisions") or [],
                "constraints": derived.get("constraints") or [],
                "open_questions": derived.get("open_questions") or [],
                "intent_type": derived.get("intent_type"),
                "comments": [c.body_raw for c in work_context.get("comments") or [] if c.body_raw],
                "epic_titles": [e.title for e in work_context.get("epics") or [] if e.title],
                "sibling_keys": [
                    (s.metadata_json or {}).get("issue_key")
                    for s in work_context.get("siblings") or []
                ],
                "scope_boundaries": derived.get("scope_boundaries") or {},
                "sprint_names": metadata.get("sprint_names") or [],
                "sprints": metadata.get("sprints") or [],
                "fix_versions": metadata.get("fix_versions") or [],
                "attachments": metadata.get("attachments") or [],
                "confluence_links": metadata.get("confluence_links") or [],
                "external_docs": metadata.get("external_docs") or [],
                "status_history": metadata.get("status_history") or [],
            },
            "inferred_context": [],
            "code_targets": code_targets,
            "code_targets_pending": code_targets_pending,
            "related_tests": [],
            "gaps": [],
            "contradictions": [],
            "context_incomplete": False,
            "overall_confidence": overall_confidence,
            "pending_relations": [],
            "timeline": timeline_payload,
        }

    async def _code_targets(
        self,
        project_id: UUID,
        user_id: str,
        query_text: str,
        fast: bool,
        cache_key: str | None,
        *,
        own_session: bool,
    ) -> tuple[list[dict[str, Any]], float]:
        async def run(session: AsyncSession) -> tuple[list[dict[str, Any]], float]:
            assembled = await self._assembler.assemble(
                user_id=UUID(user_id),
                project_id=project_id,
                query=query_text,
                limit=12,
                include_memory=False,
                include_work=False,
                db_session=session,
                fast=fast,
            )
            return [self._to_code_target(s) for s in assembled.symbols], assembled.confidence

        if own_session:
            from app.db.session import async_session_factory

            async with async_session_factory() as session:
                code_targets, confidence = await run(session)
        else:
            code_targets, confidence = await run(self._session)
        if cache_key is not None:
            from app.intelligence.artifact_cache import set_cached_context_result

            set_cached_context_result(cache_key, ([dict(t) for t in code_targets], confidence))
        return code_targets, confidence

    async def _viewer_jira_account_id(self, user_id: UUID) -> str | None:
        conn = await self._oauth.get_by_provider(user_id, "jira")
        if conn is None:
            return None
        return getattr(conn, "provider_account_id", None)

    @staticmethod
    def _build_query(entity: Any, derived: dict[str, Any]) -> str:
        requirements = derived.get("requirements") or []
        parts = [
            entity.title or "",
            " ".join(str(r) for r in requirements[:5]),
            (entity.body_raw or "")[:_QUERY_BODY_CHARS],
        ]
        return " ".join(p for p in parts if p).strip()

    @staticmethod
    def _to_code_target(symbol: dict[str, Any]) -> dict[str, Any]:
        lines = str(symbol.get("lines") or "")
        start_line: int | None = None
        end_line: int | None = None
        if "-" in lines:
            start_str, _, end_str = lines.partition("-")
            if start_str.strip().isdigit():
                start_line = int(start_str)
            if end_str.strip().isdigit():
                end_line = int(end_str)
        score = symbol.get("score")
        confidence = max(0.05, min(0.99, float(score))) if isinstance(score, (int, float)) else 0.5
        return {
            "qualified_name": symbol.get("qualified_name"),
            "file_path": symbol.get("file_path"),
            "start_line": start_line,
            "end_line": end_line,
            "signature": symbol.get("signature"),
            "confidence": confidence,
            "source": "gpt_pipeline",
            "match_channels": symbol.get("match_channels"),
        }
