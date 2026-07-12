from __future__ import annotations

from uuid import UUID

from app.core.logging import get_logger
from app.intelligence.repository import IntelligenceRepository

logger = get_logger(__name__)


class IndexReconcileService:
    """Merge remote (GitHub) and local (agent) file streams for hybrid projects."""

    def __init__(self, repository: IntelligenceRepository) -> None:
        self._repo = repository

    def reconcile(self, project_id: UUID) -> int:
        pid = str(project_id)
        local_ahead = self.count_local_ahead(project_id)
        logger.info("index.reconciled", project_id=pid, local_ahead=local_ahead)
        return local_ahead

    def count_local_ahead(self, project_id: UUID) -> int:
        pid = str(project_id)
        rows = self._repo.list_file_provenance(pid)
        count = 0
        for row in rows:
            remote_hash = row.get("remote_hash")
            local_hash = row.get("local_hash")
            if local_hash and (not remote_hash or local_hash != remote_hash):
                count += 1
        return count
