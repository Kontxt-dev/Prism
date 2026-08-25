from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import SyncJobStatus, SyncStatus, WorkProvider
from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.db.models.project_binding import ProjectBinding
from app.repositories.project_repository import ProjectRepository
from app.repositories.work_repository import ProjectBindingRepository, SyncJobRepository
from app.work.adapters.jira.service import JiraService
from app.work.adapters.linear.service import LinearService
from app.work.adapters.notion.service import NotionService
from app.work.adapters.slack.service import SlackService
from app.work.sync_orchestrator import SyncOrchestrator

WORK_SYNC_QUEUE = "work:sync:queue"


class BindingService:
    def __init__(
        self,
        session: AsyncSession,
        *,
        binding_repo: ProjectBindingRepository,
        project_repo: ProjectRepository,
        jira_service: JiraService,
        sync_jobs: SyncJobRepository,
        notion_service: NotionService | None = None,
        slack_service: SlackService | None = None,
        linear_service: LinearService | None = None,
    ) -> None:
        self._session = session
        self._bindings = binding_repo
        self._projects = project_repo
        self._jira = jira_service
        self._notion = notion_service
        self._slack = slack_service
        self._linear = linear_service
        self._sync_jobs = sync_jobs

    async def create_binding(
        self,
        *,
        user_id: UUID,
        project_id: UUID,
        provider: str,
        external_workspace_id: str,
        external_resource_id: str,
        external_meta: dict[str, Any] | None = None,
    ) -> ProjectBinding:
        project = await self._projects.get_by_id_for_user(project_id, user_id)
        if project is None:
            raise NotFoundError("Project", str(project_id))

        existing = await self._bindings.get_active_binding(
            project_id, provider, external_resource_id
        )
        if existing is not None:
            raise ConflictError(
                f"{provider} resource {external_resource_id} is already linked to this project"
            )

        binding = ProjectBinding(
            user_id=user_id,
            project_id=project_id,
            provider=provider,
            external_workspace_id=external_workspace_id,
            external_resource_id=external_resource_id,
            external_meta_json=external_meta or {},
            sync_status=SyncStatus.PENDING.value,
        )
        saved = await self._bindings.add(binding)
        await self._session.flush()
        return saved

    async def list_bindings(self, project_id: UUID, user_id: UUID) -> list[ProjectBinding]:
        project = await self._projects.get_by_id_for_user(project_id, user_id)
        if project is None:
            raise NotFoundError("Project", str(project_id))
        return await self._bindings.get_for_project(project_id)

    async def enqueue_sync(self, binding_id: UUID, *, cold: bool = False) -> UUID:
        job = await self._sync_jobs.create_job(
            binding_id, "cold_sync" if cold else "incremental_sync"
        )
        from app.infrastructure.redis_client import get_redis

        redis = get_redis()
        await redis.rpush(
            WORK_SYNC_QUEUE,
            json.dumps({"binding_id": str(binding_id), "job_id": str(job.id), "cold": cold}),
        )
        return job.id

    async def run_sync_job(self, binding_id: UUID, job_id: UUID, *, cold: bool = False) -> None:
        binding = await self._bindings.get_by_id(binding_id)
        if binding is None or not binding.is_active:
            return

        await self._sync_jobs.mark_running(job_id)
        binding.sync_status = SyncStatus.SYNCING.value
        await self._session.flush()

        try:
            if binding.provider == WorkProvider.JIRA.value:
                await self._sync_jira_binding(binding, cold=cold)
            elif binding.provider == WorkProvider.NOTION.value:
                await self._sync_notion_binding(binding, cold=cold)
            elif binding.provider == WorkProvider.SLACK.value:
                await self._sync_slack_binding(binding, cold=cold)
            elif binding.provider == WorkProvider.LINEAR.value:
                await self._sync_linear_binding(binding, cold=cold)
            else:
                raise ValidationError(f"Unsupported provider: {binding.provider}")

            await self._sync_jobs.mark_completed(job_id, cursor=binding.sync_cursor)
        except Exception as exc:
            binding.sync_status = SyncStatus.FAILED.value
            binding.last_error = str(exc)[:2000]
            await self._sync_jobs.mark_failed(job_id, str(exc)[:2000])
            await self._session.flush()
            raise

    async def _sync_jira_binding(self, binding: ProjectBinding, *, cold: bool) -> None:
        meta = dict(binding.external_meta_json or {})
        site_url = meta.get("site_url") or ""

        if not meta.get("sprint_field_id"):
            discovered = await self._jira.discover_field_ids(
                binding.user_id, cloud_id=binding.external_workspace_id
            )
            if discovered:
                meta.update(discovered)
                binding.external_meta_json = meta
                await self._session.flush()

        entities, new_cursor = await self._jira.fetch_issues(
            binding.user_id,
            cloud_id=binding.external_workspace_id,
            project_key=binding.external_resource_id,
            site_url=site_url,
            cursor=None if cold else binding.sync_cursor,
            cold=cold,
            sprint_field_id=meta.get("sprint_field_id"),
        )
        orchestrator = SyncOrchestrator(self._session)
        await orchestrator.persist_normalized_entities(
            binding, entities, reconcile_tombstones=cold
        )
        if new_cursor:
            binding.sync_cursor = new_cursor

        await self._run_github_feedback(binding)

    async def _sync_notion_binding(self, binding: ProjectBinding, *, cold: bool) -> None:
        if self._notion is None:
            raise ValidationError("Notion sync requested but NotionService is not configured")

        meta = dict(binding.external_meta_json or {})
        work_databases = list(meta.get("notion_work_databases") or [])
        entities, new_cursor = await self._notion.fetch_changes(
            binding.user_id,
            workspace_id=binding.external_workspace_id,
            cursor=None if cold else binding.sync_cursor,
            cold=cold,
            work_database_ids=work_databases,
        )
        orchestrator = SyncOrchestrator(self._session)
        await orchestrator.persist_normalized_entities(
            binding, entities, reconcile_tombstones=cold
        )
        if new_cursor:
            binding.sync_cursor = new_cursor
        await self._run_github_feedback(binding)

    async def _sync_linear_binding(self, binding: ProjectBinding, *, cold: bool) -> None:
        if self._linear is None:
            raise ValidationError("Linear sync requested but LinearService is not configured")
        team_id = binding.external_resource_id
        entities, new_cursor = await self._linear.fetch_changes(
            binding.user_id,
            team_id=team_id,
            cursor=None if cold else binding.sync_cursor,
            cold=cold,
        )
        orchestrator = SyncOrchestrator(self._session)
        await orchestrator.persist_normalized_entities(
            binding, entities, reconcile_tombstones=cold
        )
        if new_cursor:
            binding.sync_cursor = new_cursor
        await self._run_github_feedback(binding)

    async def _sync_slack_binding(self, binding: ProjectBinding, *, cold: bool) -> None:
        if self._slack is None:
            raise ValidationError("Slack sync requested but SlackService is not configured")

        entities, new_cursor = await self._slack.fetch_changes(
            binding.user_id,
            workspace_id=binding.external_workspace_id,
            channel_id=binding.external_resource_id,
            cursor=None if cold else binding.sync_cursor,
            cold=cold,
        )
        orchestrator = SyncOrchestrator(self._session)
        await orchestrator.persist_normalized_entities(
            binding, entities, reconcile_tombstones=cold
        )
        if new_cursor:
            binding.sync_cursor = new_cursor
        await self._run_github_feedback(binding)

    async def _sync_slack_binding(self, binding: ProjectBinding, *, cold: bool) -> None:
        if self._slack is None:
            raise ValidationError("Slack sync requested but SlackService is not configured")

        entities, new_cursor = await self._slack.fetch_changes(
            binding.user_id,
            workspace_id=binding.external_workspace_id,
            channel_id=binding.external_resource_id,
            cursor=None if cold else binding.sync_cursor,
            cold=cold,
        )
        orchestrator = SyncOrchestrator(self._session)
        await orchestrator.persist_normalized_entities(
            binding, entities, reconcile_tombstones=cold
        )
        if new_cursor:
            binding.sync_cursor = new_cursor

    async def _run_github_feedback(self, binding: ProjectBinding) -> None:
        try:
            from app.repositories.oauth_connection_repository import OAuthConnectionRepository
            from app.services.github_service import GitHubService
            from app.work.github_feedback import GitHubWorkFeedbackScanner

            scanner = GitHubWorkFeedbackScanner(
                self._session,
                github=GitHubService(OAuthConnectionRepository(self._session)),
                projects=ProjectRepository(self._session),
            )
            await scanner.scan_project(binding.project_id, binding.user_id)
        except Exception as exc:
            from app.core.logging import get_logger

            get_logger(__name__).warning(
                "work.github_feedback.post_sync_failed",
                project_id=str(binding.project_id),
                error=str(exc),
            )
