from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import IndexJobStatus, IndexJobType
from app.db.models.index_job import IndexJob
from app.repositories.base import BaseRepository


def _now() -> datetime:
    return datetime.now(UTC)


class IndexJobRepository(BaseRepository[IndexJob]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, IndexJob)

    async def create_job(
        self,
        *,
        project_id: UUID,
        job_type: IndexJobType | str,
        payload: dict,
        target_sha: str | None = None,
    ) -> IndexJob:
        job = IndexJob(
            project_id=project_id,
            job_type=str(job_type),
            status=IndexJobStatus.QUEUED.value,
            payload_json=json.dumps(payload),
            target_sha=target_sha,
        )
        return await self.add(job)

    async def get_active(
        self,
        project_id: UUID,
        job_type: IndexJobType | str,
    ) -> IndexJob | None:
        stmt = (
            select(IndexJob)
            .where(
                IndexJob.project_id == project_id,
                IndexJob.job_type == str(job_type),
                IndexJob.status.in_(
                    [IndexJobStatus.QUEUED.value, IndexJobStatus.RUNNING.value]
                ),
            )
            .order_by(IndexJob.created_at.desc())
            .limit(1)
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def cancel_queued(self, project_id: UUID, job_type: IndexJobType | str) -> int:
        stmt = select(IndexJob).where(
            IndexJob.project_id == project_id,
            IndexJob.job_type == str(job_type),
            IndexJob.status == IndexJobStatus.QUEUED.value,
        )
        result = await self._session.execute(stmt)
        rows = list(result.scalars().all())
        for job in rows:
            job.status = IndexJobStatus.CANCELLED.value
            job.finished_at = _now()
        if rows:
            await self._session.flush()
        return len(rows)

    async def claim_running(
        self,
        job_id: UUID,
        *,
        lease_owner: str,
        lease_seconds: int = 7200,
    ) -> IndexJob | None:
        job = await self.get_by_id(job_id)
        if job is None:
            return None
        if job.status not in (
            IndexJobStatus.QUEUED.value,
            IndexJobStatus.RUNNING.value,
        ):
            return None
        job.status = IndexJobStatus.RUNNING.value
        job.started_at = job.started_at or _now()
        job.lease_owner = lease_owner
        job.lease_until = _now() + timedelta(seconds=lease_seconds)
        job.attempt = int(job.attempt or 0) + 1
        await self._session.flush()
        return job

    async def renew_lease(
        self,
        job_id: UUID,
        *,
        lease_owner: str,
        lease_seconds: int = 7200,
    ) -> None:
        job = await self.get_by_id(job_id)
        if job is None or job.lease_owner != lease_owner:
            return
        job.lease_until = _now() + timedelta(seconds=lease_seconds)
        await self._session.flush()

    async def mark_completed(self, job_id: UUID) -> None:
        job = await self.get_by_id(job_id)
        if job:
            job.status = IndexJobStatus.COMPLETED.value
            job.finished_at = _now()
            job.lease_owner = None
            job.lease_until = None
            await self._session.flush()

    async def mark_skipped(self, job_id: UUID, reason: str | None = None) -> None:
        job = await self.get_by_id(job_id)
        if job:
            job.status = IndexJobStatus.SKIPPED.value
            job.error = (reason or "")[:2000] or None
            job.finished_at = _now()
            job.lease_owner = None
            job.lease_until = None
            await self._session.flush()

    async def mark_failed(self, job_id: UUID, error: str) -> None:
        job = await self.get_by_id(job_id)
        if job:
            job.status = IndexJobStatus.FAILED.value
            job.error = error[:2000]
            job.finished_at = _now()
            job.lease_owner = None
            job.lease_until = None
            await self._session.flush()

    async def mark_cancelled(self, job_id: UUID) -> None:
        job = await self.get_by_id(job_id)
        if job and job.status in (
            IndexJobStatus.QUEUED.value,
            IndexJobStatus.RUNNING.value,
        ):
            job.status = IndexJobStatus.CANCELLED.value
            job.finished_at = _now()
            job.lease_owner = None
            job.lease_until = None
            await self._session.flush()

    async def list_expired_leases(self, *, limit: int = 50) -> list[IndexJob]:
        stmt = (
            select(IndexJob)
            .where(
                IndexJob.status == IndexJobStatus.RUNNING.value,
                IndexJob.lease_until.is_not(None),
                IndexJob.lease_until < _now(),
            )
            .order_by(IndexJob.lease_until.asc())
            .limit(limit)
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def requeue_expired(self, job: IndexJob) -> None:
        job.status = IndexJobStatus.QUEUED.value
        job.lease_owner = None
        job.lease_until = None
        job.error = "Lease expired; requeued"
        await self._session.flush()
