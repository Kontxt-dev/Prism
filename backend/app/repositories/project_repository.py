from uuid import UUID

from sqlalchemy import select, delete as sa_delete
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.models.project import Project, ProjectEvent, ProjectFile, ProjectEdge, ProjectSymbol
from app.repositories.base import UserScopedRepository


class ProjectRepository(UserScopedRepository[Project]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, Project)

    async def create(
        self,
        *,
        user_id: UUID,
        name: str,
        root_path: str,
        source: str = "manual",
    ) -> Project:
        project = Project(user_id=user_id, name=name, root_path=root_path, source=source)
        return await self.add(project)

    async def get_by_path_for_user(self, user_id: UUID, root_path: str) -> Project | None:
        stmt = select(Project).where(
            Project.user_id == user_id,
            Project.root_path == root_path,
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_with_files(self, project_id: UUID, user_id: UUID) -> Project | None:
        stmt = (
            select(Project)
            .options(selectinload(Project.files))
            .where(Project.id == project_id, Project.user_id == user_id)
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()


class ProjectFileRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def upsert(
        self,
        *,
        project_id: UUID,
        path: str,
        language: str | None,
        content_hash: str | None,
        summary: str | None = None,
        symbol_count: int | None = None,
        symbols_json: dict | None = None,
        imports_json: dict | None = None,
        domain: str | None = None,
        embedding_point_count: int | None = None,
        deep_indexed: bool | None = None,
    ) -> ProjectFile:
        from datetime import UTC, datetime

        stmt = select(ProjectFile).where(
            ProjectFile.project_id == project_id,
            ProjectFile.path == path,
        )
        result = await self._session.execute(stmt)
        file = result.scalar_one_or_none()

        if file is None:
            file = ProjectFile(
                project_id=project_id,
                path=path,
                language=language,
                content_hash=content_hash,
                summary=summary,
                symbol_count=symbol_count,
                symbols_json=symbols_json,
                imports_json=imports_json,
                domain=domain,
                embedding_point_count=embedding_point_count or 0,
                deep_indexed=deep_indexed or False,
                last_indexed_at=datetime.now(UTC),
            )
            self._session.add(file)
        else:
            file.language = language
            file.content_hash = content_hash
            if summary is not None:
                file.summary = summary
            if symbol_count is not None:
                file.symbol_count = symbol_count
            if symbols_json is not None:
                file.symbols_json = symbols_json
            if imports_json is not None:
                file.imports_json = imports_json
            if domain is not None:
                file.domain = domain
            if embedding_point_count is not None:
                file.embedding_point_count = embedding_point_count
            if deep_indexed is not None:
                file.deep_indexed = deep_indexed
            file.last_indexed_at = datetime.now(UTC)

        await self._session.flush()
        return file

    async def get_by_project_and_path(self, project_id: UUID, path: str) -> ProjectFile | None:
        stmt = select(ProjectFile).where(
            ProjectFile.project_id == project_id,
            ProjectFile.path == path,
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_for_project(
        self,
        project_id: UUID,
        *,
        limit: int = 50000,
        offset: int = 0,
    ) -> list[ProjectFile]:
        stmt = (
            select(ProjectFile)
            .where(ProjectFile.project_id == project_id)
            .limit(limit)
            .offset(offset)
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def delete_paths(self, project_id: UUID, paths: list[str]) -> int:
        if not paths:
            return 0
        from sqlalchemy import delete

        stmt = delete(ProjectFile).where(
            ProjectFile.project_id == project_id,
            ProjectFile.path.in_(paths),
        )
        result = await self._session.execute(stmt)
        await self._session.flush()
        return result.rowcount or 0

    async def delete_for_project(self, project_id: UUID) -> None:
        from sqlalchemy import delete
        stmt = delete(ProjectFile).where(ProjectFile.project_id == project_id)
        await self._session.execute(stmt)
        await self._session.flush()


class ProjectEdgeRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def neighbors(
        self,
        project_id: UUID,
        seed_paths: set[str],
        *,
        hops: int = 2,
        limit: int = 100,
    ) -> set[str]:
        from sqlalchemy import or_, select

        if not seed_paths:
            return set()
        found = set(seed_paths)
        frontier = set(seed_paths)
        for _ in range(hops):
            if not frontier:
                break
            stmt = select(ProjectEdge).where(
                ProjectEdge.project_id == project_id,
                or_(
                    ProjectEdge.from_path.in_(frontier),
                    ProjectEdge.to_path.in_(frontier),
                ),
            )
            result = await self._session.execute(stmt)
            edges = list(result.scalars().all())
            next_frontier: set[str] = set()
            for edge in edges:
                for p in (edge.from_path, edge.to_path):
                    if p not in found:
                        next_frontier.add(p)
                        found.add(p)
            frontier = next_frontier
            if len(found) >= limit:
                break
        return found


class ProjectSymbolRepository:
    """Fast symbol lookup by name or path — backed by project_symbols table."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def upsert_for_file(
        self,
        project_id: UUID,
        path: str,
        symbols: list[dict],
        content_hash: str,
    ) -> None:
        """Replace all symbols for a file with the new set."""
        await self._session.execute(
            sa_delete(ProjectSymbol).where(
                ProjectSymbol.project_id == project_id,
                ProjectSymbol.path == path,
            )
        )
        for sym in symbols:
            self._session.add(
                ProjectSymbol(
                    project_id=project_id,
                    path=path,
                    name=sym.get("name", ""),
                    kind=sym.get("kind", "function"),
                    line_start=sym.get("line_start") or sym.get("line") or 0,
                    line_end=sym.get("line_end") or sym.get("line") or 0,
                    parent=sym.get("parent"),
                    signature=sym.get("signature"),
                    is_exported=sym.get("is_exported", False),
                    content_hash=content_hash,
                )
            )
        await self._session.flush()

    async def delete_for_paths(self, project_id: UUID, paths: set[str]) -> None:
        if not paths:
            return
        await self._session.execute(
            sa_delete(ProjectSymbol).where(
                ProjectSymbol.project_id == project_id,
                ProjectSymbol.path.in_(paths),
            )
        )
        await self._session.flush()

    async def search_by_name(
        self,
        project_id: UUID,
        tokens: set[str],
        limit: int = 50,
    ) -> list[ProjectSymbol]:
        """Return symbols whose names contain any of the given tokens (case-insensitive)."""
        if not tokens:
            return []
        from sqlalchemy import or_, func
        conditions = [
            func.lower(ProjectSymbol.name).contains(t.lower())
            for t in tokens
        ]
        stmt = (
            select(ProjectSymbol)
            .where(ProjectSymbol.project_id == project_id, or_(*conditions))
            .order_by(ProjectSymbol.is_exported.desc())
            .limit(limit)
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def list_for_paths(
        self,
        project_id: UUID,
        paths: set[str],
    ) -> list[ProjectSymbol]:
        """Return all symbols for a set of file paths."""
        if not paths:
            return []
        stmt = select(ProjectSymbol).where(
            ProjectSymbol.project_id == project_id,
            ProjectSymbol.path.in_(paths),
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())


class ProjectEventRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create(
        self,
        *,
        project_id: UUID,
        event_type: str,
        payload: dict | None = None,
    ) -> ProjectEvent:
        event = ProjectEvent(
            project_id=project_id,
            event_type=event_type,
            payload_json=payload or {},
        )
        self._session.add(event)
        await self._session.flush()
        return event

    async def list_for_project(
        self,
        project_id: UUID,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> list[ProjectEvent]:
        stmt = (
            select(ProjectEvent)
            .where(ProjectEvent.project_id == project_id)
            .order_by(ProjectEvent.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())
