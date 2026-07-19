from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.logging import get_logger
from app.repositories.work_repository import ProjectBindingRepository, WorkEntityRepository
from app.work.binding_service import BindingService
from app.work.sync_orchestrator import SyncOrchestrator

logger = get_logger(__name__)


class JiraWebhookHandler:
    def __init__(self, session: AsyncSession, binding_service: BindingService) -> None:
        self._bindings = ProjectBindingRepository(session)
        self._entities = WorkEntityRepository(session)
        self._binding_service = binding_service
        self._session = session

    def verify_signature(
        self,
        raw_body: bytes,
        *,
        signature: str | None = None,
        authorization: str | None = None,
    ) -> bool:
        secret = settings.jira_webhook_secret
        if not secret:
            # Fail closed: unsigned webhooks must not mutate work state.
            logger.warning("jira.webhook.secret_missing")
            return False

        if authorization and hmac.compare_digest(authorization, secret):
            return True

        if signature:
            normalized = signature.removeprefix("sha256=").strip()
            digest = hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
            if hmac.compare_digest(digest, normalized):
                return True
            if hmac.compare_digest(f"sha256={digest}", signature):
                return True

        return False

    async def handle_event(self, payload: dict[str, Any]) -> None:
        webhook_event = payload.get("webhookEvent") or payload.get("event") or ""
        issue = payload.get("issue") or {}
        issue_key = issue.get("key")
        fields = issue.get("fields") or {}
        project = fields.get("project") or {}
        project_key = project.get("key")

        if webhook_event == "jira:issue_deleted" and issue_key and project_key:
            await self._tombstone_issue(project_key, issue_key)
            return

        if not project_key:
            return

        bindings = await self._bindings.get_for_project_by_resource("jira", project_key)
        for binding in bindings:
            if issue_key and webhook_event in {
                "jira:issue_created",
                "jira:issue_updated",
                "comment_created",
                "comment_updated",
            }:
                await self._sync_single_issue(binding, issue_key)
            else:
                await self._binding_service.enqueue_sync(binding.id, cold=False)
            logger.info(
                "jira.webhook.handled",
                binding_id=str(binding.id),
                project_key=project_key,
                event=webhook_event,
            )

    async def _tombstone_issue(self, project_key: str, issue_key: str) -> None:
        bindings = await self._bindings.get_for_project_by_resource("jira", project_key)
        orchestrator = SyncOrchestrator(self._session)
        for binding in bindings:
            await orchestrator.tombstone_external_id(binding, f"jira:{issue_key}")
            logger.info(
                "jira.webhook.tombstoned",
                binding_id=str(binding.id),
                issue_key=issue_key,
            )

    async def _sync_single_issue(self, binding: Any, issue_key: str) -> None:
        from app.work.adapters.jira.service import JiraService
        from app.repositories.oauth_connection_repository import OAuthConnectionRepository

        meta = binding.external_meta_json or {}
        jira = JiraService(OAuthConnectionRepository(self._session))
        entities = await jira.fetch_issue(
            binding.user_id,
            cloud_id=binding.external_workspace_id,
            project_key=binding.external_resource_id,
            site_url=meta.get("site_url") or "",
            issue_key=issue_key,
        )
        if entities:
            orchestrator = SyncOrchestrator(self._session)
            await orchestrator.persist_normalized_entities(binding, entities)
