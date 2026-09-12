"""Post-index acceptance gate for enrichment speed-up rollout.

Checks plan criteria: ready_semantic, zero failed contexts, semantic_lag=0.
Run inside docker or locally with DATABASE_URL + INTELLIGENCE_DB_PATH set.

Example:
  python scripts/verify_enrichment_acceptance.py --project-id <uuid>
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path
from uuid import UUID

_BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(_BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(_BACKEND_ROOT))

from app.config import settings
from app.core.enums import IndexStatus
from app.db.models.project import Project
from app.db.session import close_db, init_db
from app.intelligence.dependencies import get_intelligence_repository, init_intelligence_store


def _context_status_counts(project_id: str) -> dict[str, int]:
    repo = get_intelligence_repository()
    rows = repo._store.fetchall(
        """
        SELECT COALESCE(context_status, 'pending') AS status, COUNT(*) AS n
        FROM code_chunks
        WHERE project_id = ? AND status = 'active'
        GROUP BY COALESCE(context_status, 'pending')
        """,
        (project_id,),
    )
    return {str(r["status"]): int(r["n"]) for r in rows}


async def _load_project(project_id: UUID) -> Project | None:
    from app.db.session import async_session_factory

    async with async_session_factory() as session:
        return await session.get(Project, project_id)


async def run(project_id: UUID) -> int:
    init_intelligence_store(Path(settings.intelligence_db_path))
    await init_db()
    try:
        project = await _load_project(project_id)
        if project is None:
            print(f"ERROR: project not found: {project_id}")
            return 1

        pid = str(project_id)
        context_counts = _context_status_counts(pid)
        failed = context_counts.get("failed", 0)
        pending = context_counts.get("pending", 0)
        semantic_lag = get_intelligence_repository().count_semantic_lag(pid)

        print(f"project: {project.name} ({project_id})")
        print(f"index_status: {project.index_status}")
        print(f"semantic_lag (postgres): {project.semantic_lag}")
        print(f"semantic_lag (intel): {semantic_lag}")
        print(f"context_status counts: {context_counts or {}}")

        failures: list[str] = []
        if project.index_status != IndexStatus.READY_SEMANTIC.value:
            failures.append(
                f"index_status={project.index_status!r} (expected {IndexStatus.READY_SEMANTIC.value!r})"
            )
        if failed > 0:
            failures.append(f"context failed={failed} (expected 0)")
        if project.semantic_lag != 0:
            failures.append(f"semantic_lag={project.semantic_lag} (expected 0)")
        if semantic_lag != 0:
            failures.append(f"intel semantic_lag={semantic_lag} (expected 0)")
        if pending > 0:
            failures.append(f"context pending={pending} (expected 0 at acceptance)")

        if failures:
            print("ACCEPTANCE FAILED:")
            for line in failures:
                print(f"  - {line}")
            return 1

        print("ACCEPTANCE PASSED: ready_semantic, failed=0, semantic_lag=0")
        return 0
    finally:
        await close_db()


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify enrichment acceptance for a project")
    parser.add_argument("--project-id", required=True, help="Project UUID")
    args = parser.parse_args()
    try:
        project_id = UUID(args.project_id)
    except ValueError:
        print(f"ERROR: invalid UUID: {args.project_id}")
        return 1
    return asyncio.run(run(project_id))


if __name__ == "__main__":
    sys.exit(main())
