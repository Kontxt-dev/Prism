from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from app.core.enums import IndexStatus, ProjectMode, ProjectSource
from app.core.logging import get_logger
from app.db.models.project import Project
from app.repositories.extension_device_repository import ExtensionDeviceRepository
from app.repositories.project_repository import ProjectRepository
from app.services.github_service import GitHubService
from app.work.adapters.jira.service import JiraService
from app.work.adapters.linear.service import LinearService
from app.work.adapters.notion.service import NotionService
from app.work.adapters.slack.service import SlackService

logger = get_logger(__name__)


class ConnectorService:
    def __init__(
        self,
        *,
        github_service: GitHubService,
        project_repository: ProjectRepository,
        extension_device_repository: ExtensionDeviceRepository,
        jira_service: JiraService | None = None,
        notion_service: NotionService | None = None,
        slack_service: SlackService | None = None,
        linear_service: LinearService | None = None,
    ) -> None:
        self._github = github_service
        self._jira = jira_service
        self._notion = notion_service
        self._slack = slack_service
        self._linear = linear_service
        self._projects = project_repository
        self._extension_devices = extension_device_repository

    async def _loaded_project(self, project: Project) -> Project:
        """Refresh ORM state so Pydantic can read server defaults (e.g. updated_at)."""
        await self._projects.session.refresh(project)
        return project

    async def github_status(self, user_id: UUID) -> dict:
        conn = await self._github.get_connection(user_id)
        return {
            "provider": "github",
            "configured": self._github.is_configured(),
            "connected": conn is not None,
            "login": conn.external_login if conn else None,
            "scopes": conn.scopes if conn else None,
        }

    async def _extension_status(self, user_id: UUID, provider: str) -> dict:
        devices = await self._extension_devices.list_for_user_and_provider(user_id, provider)
        active = [d for d in devices if d.is_active]
        return {
            "provider": provider,
            "configured": True,
            "connected": len(active) > 0,
            "login": active[0].name if active else None,
            "scopes": None,
        }

    async def chatgpt_status(self, user_id: UUID) -> dict:
        return await self._extension_status(user_id, "chatgpt")

    async def claude_status(self, user_id: UUID) -> dict:
        return await self._extension_status(user_id, "claude")

    async def jira_status(self, user_id: UUID) -> dict:
        if self._jira is None:
            return {"provider": "jira", "configured": False, "connected": False}
        conn = await self._jira.get_connection(user_id)
        return {
            "provider": "jira",
            "configured": self._jira.is_configured(),
            "connected": conn is not None,
            "login": conn.external_login if conn else None,
            "scopes": conn.scopes if conn else None,
        }

    async def notion_status(self, user_id: UUID) -> dict:
        if self._notion is None:
            return {"provider": "notion", "configured": False, "connected": False}
        conn = await self._notion.get_connection(user_id)
        return {
            "provider": "notion",
            "configured": self._notion.is_configured(),
            "connected": conn is not None,
            "login": conn.external_login if conn else None,
            "scopes": conn.scopes if conn else None,
        }

    async def slack_status(self, user_id: UUID) -> dict:
        if self._slack is None:
            return {"provider": "slack", "configured": False, "connected": False}
        conn = await self._slack.get_connection(user_id)
        return {
            "provider": "slack",
            "configured": self._slack.is_configured(),
            "connected": conn is not None,
            "login": conn.external_login if conn else None,
            "scopes": conn.scopes if conn else None,
        }

    async def linear_status(self, user_id: UUID) -> dict:
        if self._linear is None:
            return {"provider": "linear", "configured": False, "connected": False}
        conn = await self._linear.get_connection(user_id)
        return {
            "provider": "linear",
            "configured": self._linear.is_configured(),
            "connected": conn is not None,
            "login": conn.external_login if conn else None,
            "scopes": conn.scopes if conn else None,
        }

    async def list_connectors(self, user_id: UUID) -> list[dict]:
        github = await self.github_status(user_id)
        chatgpt = await self.chatgpt_status(user_id)
        claude = await self.claude_status(user_id)
        jira = await self.jira_status(user_id)
        notion = await self.notion_status(user_id)
        return [
            github,
            chatgpt,
            claude,
            jira,
            notion,
            {"provider": "sentry", "configured": False, "connected": False},
            {"provider": "cursor", "configured": False, "connected": False},
        ]

    async def create_github_project(
        self,
        *,
        user_id: UUID,
        repo_full_name: str,
        branch: str | None = None,
        name: str | None = None,
        device_id: UUID | None = None,
    ) -> Project:
        # Prefer upgrading an existing agent-only project into hybrid instead of
        # creating a second index for the same codebase.
        existing = await self._projects.get_by_github_repo(user_id, repo_full_name)
        if existing is not None:
            if device_id and existing.device_id is None:
                existing.device_id = device_id
                existing.index_mode = ProjectMode.HYBRID.value
                existing.updated_at = datetime.now(UTC)
                await self._projects.session.flush()
            return await self._loaded_project(existing)

        await self._github.ensure_unique_repo(user_id, repo_full_name)
        repos = await self._github.list_repos(user_id, per_page=100)
        repo_meta = next((r for r in repos if r["full_name"] == repo_full_name), None)
        if repo_meta is None:
            from app.core.exceptions import NotFoundError

            raise NotFoundError("GitHubRepository", repo_full_name)

        default_branch = branch or repo_meta["default_branch"]

        if device_id is not None:
            agent_projects = await self._projects.list_agent_projects_for_device(user_id, device_id)
            for candidate in agent_projects:
                if candidate.github_repo_full_name:
                    continue
                # Upgrade local agent project → hybrid github.
                candidate.github_repo_full_name = repo_full_name
                candidate.github_default_branch = default_branch
                candidate.github_remote_url = repo_meta.get("clone_url")
                candidate.source = ProjectSource.GITHUB.value
                candidate.index_mode = ProjectMode.HYBRID.value
                candidate.index_status = IndexStatus.INDEXING_STRUCTURAL.value
                candidate.updated_at = datetime.now(UTC)
                if not candidate.root_path or candidate.root_path == candidate.host_root_path:
                    candidate.root_path = str(self._github.clone_path(user_id, candidate.id))
                await self._projects.session.flush()
                logger.info(
                    "project.upgraded_to_hybrid",
                    project_id=str(candidate.id),
                    repo=repo_full_name,
                )
                return await self._loaded_project(candidate)

        project = Project(
            user_id=user_id,
            device_id=device_id,
            name=(name or repo_meta["name"]).strip(),
            root_path="pending",
            host_root_path=None,
            source=ProjectSource.GITHUB.value,
            index_mode=ProjectMode.HYBRID.value if device_id else ProjectMode.GITHUB_ONLY.value,
            github_repo_full_name=repo_full_name,
            github_default_branch=default_branch,
            github_remote_url=repo_meta.get("clone_url"),
            index_status=IndexStatus.INDEXING_STRUCTURAL.value,
        )
        project = await self._projects.add(project)
        project.root_path = str(self._github.clone_path(user_id, project.id))
        project.updated_at = datetime.now(UTC)
        await self._projects.session.flush()

        from app.intelligence.dependencies import get_intelligence_repository

        get_intelligence_repository().ensure_project(str(project.id))
        logger.info(
            "project.created_from_github",
            project_id=str(project.id),
            repo=repo_full_name,
            mode=project.index_mode,
        )
        return await self._loaded_project(project)

    async def link_agent_to_github_project(
        self,
        *,
        user_id: UUID,
        project_id: UUID,
        device_id: UUID,
        host_root_path: str,
    ) -> Project:
        from app.core.paths import normalize_agent_host_path

        project = await self._projects.get_by_id_for_user(project_id, user_id)
        if project is None:
            from app.core.exceptions import NotFoundError

            raise NotFoundError("Project", str(project_id))
        if not project.github_repo_full_name:
            from app.core.exceptions import ValidationError

            raise ValidationError("Project is not linked to a GitHub repository")

        normalized = normalize_agent_host_path(host_root_path)
        project.device_id = device_id
        project.host_root_path = normalized
        project.index_mode = ProjectMode.HYBRID.value
        project.updated_at = datetime.now(UTC)
        await self._projects.session.flush()
        return await self._loaded_project(project)
