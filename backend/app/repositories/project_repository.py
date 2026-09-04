from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.organization import OrganizationMembership
from app.db.models.project import Project
from app.repositories.base import UserScopedRepository


class ProjectRepository(UserScopedRepository[Project]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, Project)

    async def get_by_root_path(self, user_id: UUID, root_path: str) -> Project | None:
        from sqlalchemy import select

        stmt = select(Project).where(Project.user_id == user_id, Project.root_path == root_path)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_host_path(self, user_id: UUID, host_root_path: str) -> Project | None:
        from sqlalchemy import select

        stmt = select(Project).where(
            Project.user_id == user_id,
            Project.host_root_path == host_root_path,
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_github_repo(self, user_id: UUID, repo_full_name: str) -> Project | None:
        from sqlalchemy import func, select

        needle = repo_full_name.strip().lower()
        if not needle:
            return None
        stmt = select(Project).where(
            Project.user_id == user_id,
            func.lower(Project.github_repo_full_name) == needle,
            Project.is_overlay.is_(False),
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def find_github_project_in_org(
        self, org_id: UUID, repo_full_name: str
    ) -> Project | None:
        needle = repo_full_name.strip().lower()
        if not needle:
            return None
        stmt = (
            select(Project)
            .where(
                Project.organization_id == org_id,
                func.lower(Project.github_repo_full_name) == needle,
                Project.is_overlay.is_(False),
            )
            .limit(1)
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def find_github_project_for_remote(
        self,
        user_id: UUID,
        remote_url: str,
    ) -> Project | None:
        from sqlalchemy import func, select

        normalized = _normalize_github_remote(remote_url)
        if not normalized:
            return None
        # Case-insensitive: GitHub API may store Kontxt-dev/Prism while remotes
        # normalize to kontxt-dev/prism.
        stmt = select(Project).where(
            Project.user_id == user_id,
            func.lower(Project.github_repo_full_name) == normalized,
            Project.is_overlay.is_(False),
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_agent_projects_for_device(
        self, user_id: UUID, device_id: UUID
    ) -> list[Project]:
        from sqlalchemy import select

        stmt = (
            select(Project)
            .where(Project.user_id == user_id, Project.device_id == device_id)
            .order_by(Project.created_at.desc())
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def list_duplicate_candidates(self, user_id: UUID) -> list[dict]:
        """Detect likely local+GitHub duplicate pairs for the same repo/path."""
        from sqlalchemy import select

        stmt = select(Project).where(Project.user_id == user_id).order_by(Project.created_at.desc())
        result = await self._session.execute(stmt)
        projects = list(result.scalars().all())
        by_github: dict[str, list[Project]] = {}
        by_host: dict[str, list[Project]] = {}
        for p in projects:
            if p.github_repo_full_name:
                key = p.github_repo_full_name.lower()
                by_github.setdefault(key, []).append(p)
            if p.host_root_path:
                by_host.setdefault(p.host_root_path.lower(), []).append(p)
        out: list[dict] = []
        for key, group in by_github.items():
            if len(group) > 1:
                out.append(
                    {
                        "kind": "github_repo",
                        "key": key,
                        "project_ids": [str(p.id) for p in group],
                        "guidance": "Keep one project and link hybrid; do not merge indexes silently",
                    }
                )
        for key, group in by_host.items():
            if len(group) > 1:
                out.append(
                    {
                        "kind": "host_path",
                        "key": key,
                        "project_ids": [str(p.id) for p in group],
                        "guidance": "Multiple projects share the same host path; prefer one hybrid project",
                    }
                )
        return out

    async def list_github_for_user(self, user_id: UUID) -> list[Project]:
        from sqlalchemy import select

        stmt = (
            select(Project)
            .where(Project.user_id == user_id, Project.github_repo_full_name.is_not(None))
            .order_by(Project.created_at.desc())
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def list_by_github_repo(self, repo_full_name: str) -> list[Project]:
        needle = repo_full_name.strip().lower()
        if not needle:
            return []
        stmt = (
            select(Project)
            .where(
                func.lower(Project.github_repo_full_name) == needle,
                Project.is_overlay.is_(False),
            )
            .order_by(Project.created_at.desc())
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def list_for_user_or_member(self, user_id: UUID, *, limit: int = 100) -> list[Project]:
        stmt = (
            select(Project)
            .outerjoin(
                OrganizationMembership,
                (OrganizationMembership.organization_id == Project.organization_id)
                & (OrganizationMembership.user_id == user_id),
            )
            .where(
                or_(Project.user_id == user_id, OrganizationMembership.id.is_not(None)),
                Project.is_overlay.is_(False),
            )
            .distinct()
            .order_by(Project.created_at.desc())
            .limit(limit)
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def find_team_github_project_for_member(
        self, user_id: UUID, remote_url: str
    ) -> Project | None:
        normalized = _normalize_github_remote(remote_url)
        if not normalized:
            return None
        stmt = (
            select(Project)
            .join(
                OrganizationMembership,
                OrganizationMembership.organization_id == Project.organization_id,
            )
            .where(
                OrganizationMembership.user_id == user_id,
                func.lower(Project.github_repo_full_name) == normalized,
                Project.is_overlay.is_(False),
            )
            .limit(1)
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def organization_id_for_user(self, user_id: UUID) -> UUID | None:
        stmt = (
            select(OrganizationMembership.organization_id)
            .where(OrganizationMembership.user_id == user_id)
            .order_by(OrganizationMembership.id.asc())
            .limit(1)
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()


def _normalize_github_remote(remote_url: str) -> str | None:
    url = remote_url.strip().rstrip("/")
    if url.endswith(".git"):
        url = url[:-4]
    for prefix in ("git@github.com:", "https://github.com/", "http://github.com/"):
        if url.startswith(prefix):
            return url[len(prefix) :].lower()
    return None
