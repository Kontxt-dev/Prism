from __future__ import annotations

import asyncio
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.intelligence.dependencies import get_intelligence_repository
from app.repositories.oauth_connection_repository import OAuthConnectionRepository
from app.work.feedback import FeedbackFlywheel
from app.work.historical_matcher import HistoricalMatcher
from app.work.linker.reranker import IssueLocalizationReranker
from app.work.linker_calibration import LinkerCalibrationService
from app.work.permissions import PermissionFilter
from app.work.recall.anchor import AnchorResolver
from app.work.recall.expander import ContextExpander
from app.work.recall.ranker import ContextRanker
from app.work.thin_ticket import ThinTicketReconstructor

logger = get_logger(__name__)


class WorkRecallService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._anchor = AnchorResolver(session)
        self._expander = ContextExpander(session)
        self._ranker = ContextRanker()
        self._thin = ThinTicketReconstructor(session)
        self._permissions = PermissionFilter()
        self._flywheel = FeedbackFlywheel(session)
        self._calibration = LinkerCalibrationService(session)
        self._oauth = OAuthConnectionRepository(session)
        self._historical = HistoricalMatcher(session)
        self._reranker = IssueLocalizationReranker(use_llm=False)

    async def build_snapshot(
        self,
        project_id: UUID,
        *,
        user_id: str,
        work_key: str | None = None,
        message: str | None = None,
        live: bool = False,
    ) -> dict[str, Any]:
        viewer_jira_account_id = await self._viewer_jira_account_id(UUID(user_id))
        entity, _confidence = await self._anchor.resolve(
            project_id,
            work_key=work_key,
            message=message,
            viewer_jira_account_id=viewer_jira_account_id,
        )
        self._permissions.assert_can_view(
            entity, user_id=viewer_jira_account_id or user_id
        )

        # Live top-up is best-effort; failures keep the cached entity.
        if live:
            entity = await self._live_topup(entity, user_id)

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
        work_context["related_docs"] = self._permissions.filter_entities(
            work_context.get("related_docs") or [],
            user_id=viewer_jira_account_id or user_id,
        )
        work_context["related_logs"] = self._permissions.filter_entities(
            work_context.get("related_logs") or [],
            user_id=viewer_jira_account_id or user_id,
        )

        code_context = await self._expander.expand_code(entity)
        thin_context = await self._thin.reconstruct(
            entity, work_context, code_context=code_context
        )

        source_multipliers = await self._calibration.get_source_multipliers(project_id)
        rejection_penalties = await self._calibration.get_rejection_penalties(project_id)

        local_ahead = await asyncio.to_thread(self._local_ahead_paths, str(project_id))
        merged_targets = (thin_context.get("pattern_matches") or []) + (
            code_context.get("code_targets") or []
        )

        derived = work_context.get("derived") or {}
        query_text = f"{entity.title or ''} {' '.join((derived.get('requirements') or [])[:3])}"
        try:
            merged_targets = await self._reranker.rerank(
                query_text, merged_targets, limit=30
            )
        except Exception as exc:
            logger.warning("recall.rerank_failed", error=str(exc))

        ranked_targets = self._ranker.rank_code_targets(
            merged_targets,
            entity_updated_at=entity.source_updated_at,
            local_ahead_paths=local_ahead,
            source_multipliers=source_multipliers,
            rejection_penalties=rejection_penalties,
        )
        ranked_targets = self._dedupe_targets(ranked_targets)

        metadata = entity.metadata_json or {}
        contradictions = thin_context.get("contradictions") or []
        pending = await self._flywheel.list_pending_relations(project_id, entity.id)

        similar_resolved: list[dict[str, Any]] = []
        try:
            similar_resolved = await self._historical.find_similar_resolved(entity, limit=3)
        except Exception as exc:
            logger.warning("recall.historical_failed", error=str(exc))

        timeline = work_context.get("timeline") or []
        timeline_payload = [
            {
                "event_type": ev.event_type,
                "occurred_at": ev.occurred_at.isoformat() if ev.occurred_at else None,
                "payload": ev.payload_json,
            }
            for ev in timeline
        ]

        work_key_out = metadata.get("issue_key") or entity.external_id
        return {
            "project_id": str(project_id),
            "work_key": work_key_out,
            # Flat fields for chat tool formatters
            "title": entity.title,
            "status": entity.status,
            "provider": entity.provider,
            "url": entity.external_url,
            "body_raw": entity.body_raw,
            "requirements": derived.get("requirements") or [],
            "technical_decisions": derived.get("decisions") or [],
            "related_docs": [
                {
                    "work_key": (d.metadata_json or {}).get("issue_key"),
                    "title": d.title,
                    "provider": d.provider,
                    "url": d.external_url,
                }
                for d in work_context.get("related_docs") or []
            ],
            "related_logs": [
                {
                    "title": log.title,
                    "provider": log.provider,
                    "url": log.external_url,
                    "service": (log.metadata_json or {}).get("service"),
                    "top_file": (log.metadata_json or {}).get("top_file"),
                    "exception_type": (log.metadata_json or {}).get("exception_type"),
                    "level": (log.metadata_json or {}).get("level"),
                    "count": (log.metadata_json or {}).get("count"),
                }
                for log in work_context.get("related_logs") or []
            ],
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
                "comments": [
                    c.body_raw for c in work_context.get("comments") or [] if c.body_raw
                ],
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
            "inferred_context": thin_context.get("claims") or [],
            "code_targets": ranked_targets[:10],
            "related_tests": code_context.get("related_tests") or [],
            "gaps": thin_context.get("gaps") or [],
            "contradictions": contradictions,
            "similar_resolved": similar_resolved,
            "context_incomplete": thin_context.get("context_incomplete", False)
            or bool(contradictions),
            "overall_confidence": self._ranker.overall_confidence(
                ranked_targets, derived, contradictions=contradictions
            ),
            "pending_relations": [
                {
                    "id": str(rel.id),
                    "to_target_type": rel.to_target_type,
                    "to_target_id": rel.to_target_id,
                    "relation_type": rel.relation_type,
                    "confidence": rel.confidence,
                    "source": rel.source,
                    "evidence": rel.evidence_json,
                }
                for rel in pending
            ],
            "timeline": timeline_payload,
        }

    async def _live_topup(self, entity: Any, user_id: str) -> Any:
        """Best-effort refresh of status/title/body from the provider API."""
        try:
            if entity.provider == "jira":
                return await self._live_topup_jira(entity, user_id)
            if entity.provider == "notion":
                return await self._live_topup_notion(entity, user_id)
        except Exception as exc:
            logger.warning("recall.live_topup_failed", error=str(exc), provider=entity.provider)
        return entity

    async def _live_topup_jira(self, entity: Any, user_id: str) -> Any:
        from datetime import UTC, datetime

        from app.repositories.work_repository import ProjectBindingRepository
        from app.work.adapters.jira.service import JiraService

        metadata = entity.metadata_json or {}
        issue_key = metadata.get("issue_key")
        if not issue_key:
            return entity

        bindings = ProjectBindingRepository(self._session)
        project_bindings = await bindings.get_for_project(entity.project_id, provider="jira")
        if not project_bindings:
            return entity
        binding = project_bindings[0]
        meta = binding.external_meta_json or {}
        cloud_id = meta.get("cloud_id") or binding.external_resource_id
        site_url = meta.get("site_url") or ""
        project_key = meta.get("project_key") or issue_key.split("-")[0]
        if not cloud_id:
            return entity

        jira = JiraService(self._oauth)
        bundle = await jira.fetch_issue(
            UUID(user_id),
            cloud_id=cloud_id,
            project_key=project_key,
            site_url=site_url,
            issue_key=issue_key,
            sprint_field_id=meta.get("sprint_field_id"),
        )
        if not bundle:
            return entity

        # First item in the normalized bundle is the work_item itself.
        fresh = next((item for item in bundle if item.entity_type == "work_item"), None)
        if fresh is None:
            return entity

        entity.title = fresh.title or entity.title
        entity.status = fresh.status or entity.status
        entity.body_raw = fresh.body_raw or entity.body_raw
        entity.source_updated_at = fresh.source_updated_at or datetime.now(UTC)
        return entity

    async def _live_topup_notion(self, entity: Any, user_id: str) -> Any:
        from datetime import datetime

        from app.work.adapters.notion.service import NotionService

        metadata = entity.metadata_json or {}
        page_id = metadata.get("page_id")
        if not page_id and isinstance(entity.external_id, str) and entity.external_id.startswith(
            "notion:"
        ):
            page_id = entity.external_id.removeprefix("notion:")
        if not page_id:
            return entity

        notion = NotionService(self._oauth)
        fresh_page = await notion.fetch_page(UUID(user_id), page_id)
        if not fresh_page:
            return entity

        last_edited = fresh_page.get("last_edited_time")
        if last_edited:
            entity.source_updated_at = datetime.fromisoformat(
                str(last_edited).replace("Z", "+00:00")
            )
        return entity

    async def _viewer_jira_account_id(self, user_id: UUID) -> str | None:
        conn = await self._oauth.get_by_provider(user_id, "jira")
        if conn is None:
            return None
        return getattr(conn, "provider_account_id", None)

    def _local_ahead_paths(self, project_id: str) -> set[str]:
        repo = get_intelligence_repository()
        paths: set[str] = set()
        for row in repo.list_file_provenance(project_id):
            if row.get("local_hash") and row.get("remote_hash"):
                if row["local_hash"] != row["remote_hash"]:
                    paths.add(row["path"])
        return paths

    def _dedupe_targets(self, targets: list[dict[str, Any]]) -> list[dict[str, Any]]:
        best: dict[str, dict[str, Any]] = {}
        for target in targets:
            key = target.get("symbol_id") or target.get("file_path") or ""
            if not key:
                continue
            if key not in best or float(target.get("confidence") or 0) > float(
                best[key].get("confidence") or 0
            ):
                best[key] = target
        return sorted(best.values(), key=lambda t: float(t.get("confidence") or 0), reverse=True)
