"""Integration tests for find_relevant_files (F19)."""
from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.enums import IndexStatus, ProjectSource
from app.core.security import hash_password
from app.indexer.retriever import find_relevant_files
from app.repositories.project_repository import ProjectFileRepository, ProjectRepository
from app.repositories.user_repository import UserRepository


@pytest.mark.asyncio
async def test_find_relevant_files_ranks_auth_paths(db_engine):
    factory = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as session:
        user = await UserRepository(session).create_account(
            email=f"retrieve-{uuid4()}@example.com",
            password_hash=hash_password("securepass123"),
            full_name="Retrieve Test",
            company=None,
            job_title=None,
            terms_version="2025-06-21",
        )
        project = await ProjectRepository(session).create(
            user_id=user.id,
            name="Retrieve Project",
            root_path="/tmp/demo",
            source=ProjectSource.MANUAL,
        )
        project.index_status = IndexStatus.READY_FAST
        await session.commit()
        project_id = project.id

        file_repo = ProjectFileRepository(session)
        await file_repo.upsert(
            project_id=project_id,
            path="backend/app/api/routes/auth.py",
            language="python",
            content_hash="a" * 64,
            summary="JWT login and session endpoints",
            symbol_count=2,
            symbols_json={"symbols": [{"name": "login_user"}, {"name": "refresh_token"}]},
            domain="api",
        )
        await file_repo.upsert(
            project_id=project_id,
            path="frontend/public/logo.png",
            language=None,
            content_hash="b" * 64,
            summary="static asset",
            symbol_count=0,
            domain=None,
        )
        await session.commit()

        scored = await find_relevant_files(
            project_id,
            "fix authentication login bug in JWT handler",
            session,
            limit=5,
        )

    assert len(scored) >= 1
    assert scored[0].path == "backend/app/api/routes/auth.py"
    assert scored[0].score > 0
