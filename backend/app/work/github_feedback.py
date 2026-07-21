from __future__ import annotations

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.repositories.project_repository import ProjectRepository
from app.repositories.work_repository import ProjectBindingRepository
from app.services.github_service import GitHubService
from app.work.feedback import FeedbackFlywheel

logger = get_logger(__name__)


class GitHubWorkFeedbackScanner:
    """Scan recent commits for Jira issue keys and promote work→code links."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        github: GitHubService,
        projects: ProjectRepository,
    ) -> None:
        self._session = session
        self._github = github
        self._projects = projects
        self._flywheel = FeedbackFlywheel(session)
        self._bindings = ProjectBindingRepository(session)

    async def scan_project(self, project_id: UUID, user_id: UUID) -> int:
        project = await self._projects.get_by_id(project_id)
        if project is None or not project.github_repo_full_name:
            return 0

        bindings = await self._bindings.get_for_project(project_id, provider="jira")
        if not bindings:
            return 0

        branch = project.github_default_branch or "main"
        commits = await self._github.list_recent_commits_with_files(
            user_id,
            repo_full_name=project.github_repo_full_name,
            branch=branch,
            limit=100,
        )

        recorded = 0
        for commit in commits:
            message = commit.get("message") or ""
            issue_keys = FeedbackFlywheel.extract_issue_keys(message)
            if not issue_keys:
                branch_keys = FeedbackFlywheel.extract_issue_keys(commit.get("branch") or "")
                issue_keys = branch_keys
            if not issue_keys:
                continue

            changed_files = commit.get("changed_files") or []
            if not changed_files:
                continue

            for issue_key in issue_keys[:3]:
                saved = await self._flywheel.record_dev_artifact(
                    project_id=project_id,
                    issue_key=issue_key,
                    changed_files=changed_files,
                    artifact_type="commit",
                    artifact_id=commit.get("sha") or "",
                )
                recorded += len(saved)

        logger.info(
            "work.github_feedback.scanned",
            project_id=str(project_id),
            commits=len(commits),
            relations=recorded,
        )
        return recorded
