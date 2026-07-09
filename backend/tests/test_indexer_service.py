"""Integration tests for IndexerService fast scan and remote batch ingest."""
from __future__ import annotations

import asyncio
import base64
import hashlib
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.enums import IndexStatus, ProjectSource
from app.core.security import hash_password
from app.indexer.service import IndexerService, init_indexer
from app.repositories.project_repository import ProjectFileRepository, ProjectRepository
from app.repositories.user_repository import UserRepository
from app.schemas.bridge_index import RemoteFileEntry


@pytest.fixture
def indexer(db_engine) -> IndexerService:
    factory = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    return init_indexer(factory)


async def _create_project(
    db_engine,
    *,
    root_path: str,
    host_root: str | None = None,
    status: str = IndexStatus.PENDING,
):
    factory = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as session:
        user = await UserRepository(session).create_account(
            email=f"indexer-{uuid4()}@example.com",
            password_hash=hash_password("securepass123"),
            full_name="Indexer Test",
            company=None,
            job_title=None,
            terms_version="2025-06-21",
        )
        project = await ProjectRepository(session).create(
            user_id=user.id,
            name="Indexer Project",
            root_path=root_path,
            source=ProjectSource.MANUAL,
        )
        if host_root:
            project.host_root_path = host_root
        project.index_status = status
        await session.commit()
        return project.id


@pytest.mark.asyncio
async def test_fast_scan_indexes_local_project(indexer: IndexerService, db_engine, tmp_path, monkeypatch):
    monkeypatch.setattr("app.indexer.service.settings.google_api_key", "")
    root = tmp_path / f"scan-{uuid4().hex[:8]}"
    root.mkdir()
    (root / "main.py").write_text(
        "import os\n\ndef main():\n    return os.getcwd()\n",
        encoding="utf-8",
    )
    (root / "util.py").write_text("def helper():\n    pass\n", encoding="utf-8")

    project_id = await _create_project(db_engine, root_path=str(root))

    await indexer._structural_scan(project_id, str(root))
    await asyncio.sleep(0.1)

    factory = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as session:
        project = await ProjectRepository(session).get_by_id(project_id)
        files = await ProjectFileRepository(session).list_for_project(project_id, limit=100)

    assert project is not None
    assert project.index_status == IndexStatus.READY_FAST
    assert project.file_count == 2
    paths = {f.path for f in files}
    assert "main.py" in paths
    assert "util.py" in paths
    assert any(f.symbols_json for f in files)


@pytest.mark.asyncio
async def test_remote_batch_incremental_preserves_ready_fast(indexer: IndexerService, db_engine, monkeypatch):
    monkeypatch.setattr("app.indexer.service.settings.google_api_key", "")
    host_root = f"/tmp/prism-test-{uuid4().hex[:8]}"
    content = b"def delta():\n    return 42\n"
    content_hash = hashlib.sha256(content).hexdigest()
    entry = RemoteFileEntry(
        path="delta.py",
        language="python",
        content_hash=content_hash,
        content_b64=base64.b64encode(content).decode("ascii"),
    )

    project_id = await _create_project(
        db_engine,
        root_path="/workspace",
        host_root=host_root,
        status=IndexStatus.READY_FAST,
    )

    file_count, status = await indexer.ingest_remote_batch(
        project_id=project_id,
        host_root=host_root,
        files=[entry],
        done=False,
        batch_index=0,
    )

    assert file_count == 1
    assert status == IndexStatus.READY_FAST

    factory = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as session:
        project = await ProjectRepository(session).get_by_id(project_id)
    assert project.index_status == IndexStatus.READY_FAST


@pytest.mark.asyncio
async def test_remote_batch_done_sets_ready_fast(indexer: IndexerService, db_engine, monkeypatch):
    monkeypatch.setattr("app.indexer.service.settings.google_api_key", "")
    host_root = f"/tmp/prism-done-{uuid4().hex[:8]}"
    content = b"x = 1\n"
    content_hash = hashlib.sha256(content).hexdigest()
    entry = RemoteFileEntry(
        path="only.py",
        language="python",
        content_hash=content_hash,
        content_b64=base64.b64encode(content).decode("ascii"),
    )

    project_id = await _create_project(
        db_engine,
        root_path="/workspace",
        host_root=host_root,
        status=IndexStatus.INDEXING_FAST,
    )

    _, status = await indexer.ingest_remote_batch(
        project_id=project_id,
        host_root=host_root,
        files=[entry],
        done=True,
        batch_index=0,
        total_batches=1,
    )

    assert status == IndexStatus.READY_FAST

    factory = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as session:
        project = await ProjectRepository(session).get_by_id(project_id)
    assert project.index_status == IndexStatus.READY_FAST
    assert project.file_count == 1


@pytest.mark.asyncio
async def test_remote_batch_symbolless_file_does_not_crash(indexer: IndexerService, db_engine, monkeypatch):
    """Files with no extractable symbols must not break remote ingest."""
    monkeypatch.setattr("app.indexer.service.settings.google_api_key", "")
    host_root = f"/tmp/prism-symbolless-{uuid4().hex[:8]}"
    content = b"x = 1\n"
    content_hash = hashlib.sha256(content).hexdigest()
    entry = RemoteFileEntry(
        path="config.py",
        language="python",
        content_hash=content_hash,
        content_b64=base64.b64encode(content).decode("ascii"),
    )

    project_id = await _create_project(
        db_engine,
        root_path="/workspace",
        host_root=host_root,
        status=IndexStatus.INDEXING_FAST,
    )

    file_count, status = await indexer.ingest_remote_batch(
        project_id=project_id,
        host_root=host_root,
        files=[entry],
        done=True,
        batch_index=0,
        total_batches=1,
    )

    assert file_count == 1
    assert status == IndexStatus.READY_FAST

    factory = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as session:
        files = await ProjectFileRepository(session).list_for_project(project_id, limit=10)
    assert len(files) == 1
    assert files[0].path == "config.py"
