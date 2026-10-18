"""Durable edges between error-signature digests and open work items."""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.core.enums import WorkEntityType, WorkRelationType
from app.work.linker.log_ticket_score import score_digest_ticket_match

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.db.models.work_entity import WorkEntity

_RESOLVED = frozenset(
    {"done", "resolved", "closed", "complete", "completed", "cancelled", "canceled"}
)
_MIN_SCORE = 0.7
_MAX_LINKS_PER_DIGEST = 5
_MAX_TICKETS_SCAN = 80
_MAX_DIGESTS_SCAN = 60

__all__ = ["LogTicketLinker", "score_digest_ticket_match"]


class LogTicketLinker:
    """Create work_relations between LOG digests and matching work_items."""

    def __init__(self, session: AsyncSession) -> None:
        from app.repositories.work_repository import WorkEntityRepository, WorkRelationRepository

        self._session = session
        self._entities = WorkEntityRepository(session)
        self._relations = WorkRelationRepository(session)

    async def link_digest(self, digest: WorkEntity) -> int:
        from app.core.logging import get_logger

        logger = get_logger(__name__)
        if digest.entity_type != WorkEntityType.LOG.value:
            return 0
        meta = digest.metadata_json or {}
        top_file = str(meta.get("top_file") or "")
        exception = str(meta.get("exception_type") or "")
        service = str(meta.get("service") or "")
        if not top_file and not exception and not service:
            if not (digest.title or "").strip():
                return 0

        tickets = await self._entities.list_for_project(
            digest.project_id,
            entity_type=WorkEntityType.WORK_ITEM.value,
            limit=_MAX_TICKETS_SCAN,
        )
        linked = 0
        for ticket in tickets:
            status = (ticket.status or "").lower()
            if status in _RESOLVED:
                continue
            score = score_digest_ticket_match(
                top_file=top_file,
                exception_type=exception,
                service=service,
                digest_title=digest.title or "",
                ticket_title=ticket.title or "",
                ticket_body=ticket.body_raw or "",
            )
            if score < _MIN_SCORE:
                continue
            await self._relations.upsert_relation(
                project_id=digest.project_id,
                from_entity_id=digest.id,
                to_entity_id=ticket.id,
                relation_type=WorkRelationType.RELATES_TO.value,
                confidence=score,
                source="log_ticket",
                evidence_json={
                    "top_file": top_file or None,
                    "exception_type": exception or None,
                    "service": service or None,
                    "score": score,
                },
            )
            linked += 1
            if linked >= _MAX_LINKS_PER_DIGEST:
                break
        if linked:
            logger.info(
                "log_ticket.digest_linked",
                digest_id=str(digest.id),
                links=linked,
                top_file=top_file or None,
            )
        return linked

    async def link_ticket(self, ticket: WorkEntity) -> int:
        """When a work item changes, attach matching LOG digests."""
        from app.core.logging import get_logger

        logger = get_logger(__name__)
        if ticket.entity_type != WorkEntityType.WORK_ITEM.value:
            return 0
        status = (ticket.status or "").lower()
        if status in _RESOLVED:
            return 0

        digests = await self._entities.list_for_project(
            ticket.project_id,
            entity_type=WorkEntityType.LOG.value,
            limit=_MAX_DIGESTS_SCAN,
        )
        linked = 0
        for digest in digests:
            meta = digest.metadata_json or {}
            score = score_digest_ticket_match(
                top_file=str(meta.get("top_file") or ""),
                exception_type=str(meta.get("exception_type") or ""),
                service=str(meta.get("service") or ""),
                digest_title=digest.title or "",
                ticket_title=ticket.title or "",
                ticket_body=ticket.body_raw or "",
            )
            if score < _MIN_SCORE:
                continue
            await self._relations.upsert_relation(
                project_id=ticket.project_id,
                from_entity_id=digest.id,
                to_entity_id=ticket.id,
                relation_type=WorkRelationType.RELATES_TO.value,
                confidence=score,
                source="log_ticket",
                evidence_json={
                    "top_file": meta.get("top_file"),
                    "exception_type": meta.get("exception_type"),
                    "service": meta.get("service"),
                    "score": score,
                    "direction": "ticket_sync",
                },
            )
            linked += 1
            if linked >= _MAX_LINKS_PER_DIGEST:
                break
        if linked:
            logger.info(
                "log_ticket.ticket_linked",
                ticket_id=str(ticket.id),
                links=linked,
            )
        return linked
