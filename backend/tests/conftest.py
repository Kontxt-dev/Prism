import os

# Allow host-side pytest against Docker Postgres (see docs/CODEBASE_INDEXING.md).
if os.getenv("TEST_DATABASE_URL"):
    os.environ.setdefault("DATABASE_URL", os.environ["TEST_DATABASE_URL"])
if os.getenv("TEST_REDIS_URL"):
    os.environ["REDIS_URL"] = os.environ["TEST_REDIS_URL"]
elif not os.getenv("REDIS_URL"):
    os.environ["REDIS_URL"] = "redis://localhost:6379/15"
os.environ.setdefault("QDRANT_ENABLED", "false")
os.environ.setdefault("PRISM_DISABLE_BACKGROUND_SCAN", "1")
os.environ.setdefault("RUN_ENRICHMENT_WORKER", "false")

from collections.abc import AsyncGenerator
from pathlib import Path
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.api.dependencies import get_db
from app.config import settings
from app.db.session import close_db
from app.infrastructure.redis_client import close_redis, get_redis, init_redis
from app.intelligence.dependencies import init_intelligence_store
from app.main import create_app

TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL", settings.database_url)
TERMS_VERSION = settings.terms_version


def auth_headers(access_token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {access_token}"}


def register_payload(email: str | None = None) -> dict:
    return {
        "email": email or f"user-{uuid4()}@example.com",
        "password": "securepass123",
        "full_name": "Test User",
        "company": "Acme Inc",
        "job_title": "Engineer",
        "terms_accepted": True,
        "terms_version": TERMS_VERSION,
    }


async def register_user(
    client: AsyncClient,
    email: str | None = None,
) -> tuple[str, str, str, str]:
    payload = register_payload(email)
    created = await client.post("/api/v1/auth/register", json=payload)
    assert created.status_code == 201
    body = created.json()
    return body["user"]["id"], body["access_token"], body["refresh_token"], payload["email"]


async def register_user_with_api_key(
    client: AsyncClient,
    email: str | None = None,
) -> tuple[str, str, str]:
    user_id, token, _, registered_email = await register_user(client, email)
    issued = await client.post(
        f"/api/v1/users/{user_id}/api-key",
        headers=auth_headers(token),
    )
    assert issued.status_code == 201
    api_key = issued.json()["api_key"]
    return user_id, api_key, registered_email


@pytest.fixture
async def db_engine():
    engine = create_async_engine(TEST_DATABASE_URL, poolclass=NullPool)
    yield engine
    await engine.dispose()


@pytest.fixture
async def db_session(db_engine) -> AsyncGenerator[AsyncSession, None]:
    # Do not wrap in an outer txn: structural/enrichment workers open their own
    # sessions and must see committed rows from API requests.
    session = AsyncSession(db_engine, expire_on_commit=False)
    try:
        yield session
    finally:
        await session.close()


@pytest.fixture
async def client(db_session: AsyncSession, tmp_path: Path) -> AsyncGenerator[AsyncClient, None]:
    intelligence_db = tmp_path / "intelligence.db"
    os.environ["INTELLIGENCE_DB_PATH"] = str(intelligence_db)
    os.environ["QDRANT_ENABLED"] = "false"
    init_intelligence_store(intelligence_db)
    app = create_app(testing=True)

    async def override_get_db() -> AsyncGenerator[AsyncSession, None]:
        try:
            yield db_session
            await db_session.commit()
        except Exception:
            await db_session.rollback()
            raise

    app.dependency_overrides[get_db] = override_get_db

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
        # Init Redis on the same event loop that runs the test body / ASGI app.
        # The background queue services use the global SQLAlchemy engine; dispose
        # pooled asyncpg connections inherited from a previous pytest event loop.
        await close_db()
        await close_redis()
        await init_redis()
        await get_redis().flushdb()
        yield ac

    app.dependency_overrides.clear()
    await close_redis()
    await close_db()
