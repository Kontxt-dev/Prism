"""Grafana unified-alerting webhook receiver (Prometheus rules via Grafana)."""

from __future__ import annotations

import hashlib
import hmac
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.enums import WorkEntityType
from app.core.logging import get_logger
from app.db.models.project import Project
from app.db.models.work_entity import WorkEntity
from app.repositories.work_repository import WorkEntityRepository

logger = get_logger(__name__)


class GrafanaWebhookHandler:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._entities = WorkEntityRepository(session)

    def verify_signature(self, authorization_header: str | None) -> bool:
        secret = settings.grafana_webhook_secret
        if not secret:
            logger.warning("grafana.webhook.secret_missing")
            return False

        if not authorization_header:
            return False

        # Support both 'Bearer <secret>' and raw '<secret>' header values
        token = authorization_header.removeprefix("Bearer ").strip()
        return hmac.compare_digest(secret.strip(), token)

    async def handle_event(self, payload: dict[str, Any]) -> dict[str, Any]:
        logger.info(
            "grafana.webhook.received",
            title=payload.get("title"),
            rule_name=payload.get("ruleName"),
            state=payload.get("state"),
        )

        rule_id = str(
            payload.get("ruleId")
            or payload.get("fingerprint")
            or payload.get("ruleName")
            or payload.get("title")
            or "grafana_alert"
        )
        rule_name = payload.get("ruleName") or payload.get("title") or "Grafana Alert"
        state = payload.get("state") or "alerting"
        message = payload.get("message") or ""
        dashboard_url = payload.get("dashboardURL") or ""
        panel_url = payload.get("panelURL") or ""
        eval_matches = payload.get("evalMatches") or []

        matches_summary = "\n".join(
            f"- {m.get('metric', 'metric')}: {m.get('value', '')}"
            for m in eval_matches
            if isinstance(m, dict)
        )
        body = f"State: {state.upper()}\nMessage: {message}\n"
        if matches_summary:
            body += f"\nEvaluation Matches:\n{matches_summary}"
        if dashboard_url:
            body += f"\nDashboard: {dashboard_url}"

        # Attach to the first project until project-scoped webhook routing exists.
        stmt = select(Project).limit(1)
        res = await self._session.execute(stmt)
        project = res.scalar_one_or_none()

        if project:
            body_hash = hashlib.sha256(body.encode("utf-8")).hexdigest()
            existing = await self._entities.get_by_external_id(
                project.id, "grafana", rule_id
            )

            if existing:
                existing.title = f"[Grafana Alert] {rule_name}"
                existing.body_raw = body
                existing.status = state
                existing.external_url = dashboard_url or panel_url
                existing.content_hash = body_hash
                existing.metadata_json = {
                    "rule_id": rule_id,
                    "rule_name": rule_name,
                    "state": state,
                    "eval_matches": eval_matches,
                    "dashboard_url": dashboard_url,
                    "panel_url": panel_url,
                }
                existing.source_updated_at = datetime.now(UTC)
                entity = existing
            else:
                entity = WorkEntity(
                    project_id=project.id,
                    entity_type=WorkEntityType.ALERT.value,
                    provider="grafana",
                    external_id=rule_id,
                    title=f"[Grafana Alert] {rule_name}",
                    body_raw=body,
                    status=state,
                    external_url=dashboard_url or panel_url,
                    content_hash=body_hash,
                    metadata_json={
                        "rule_id": rule_id,
                        "rule_name": rule_name,
                        "state": state,
                        "eval_matches": eval_matches,
                        "dashboard_url": dashboard_url,
                        "panel_url": panel_url,
                    },
                    source_updated_at=datetime.now(UTC),
                )
                await self._entities.upsert_entity(entity)

            await self._session.flush()
            await self._index_alert(entity)

        logger.info(
            "grafana.webhook.processed",
            rule_name=rule_name,
            state=state,
            matches_count=len(eval_matches),
            dashboard_url=dashboard_url,
        )

        return {
            "status": "processed",
            "rule_name": rule_name,
            "state": state,
            "message": message,
            "dashboard_url": dashboard_url,
            "panel_url": panel_url,
        }

    async def _index_alert(self, entity: WorkEntity) -> None:
        """Best-effort FTS index so chat/work search can surface alerts."""
        try:
            from app.intelligence.dependencies import get_intelligence_store
            from app.work.work_intelligence_repository import WorkIntelligenceRepository

            store = get_intelligence_store()
            work_intel = WorkIntelligenceRepository(store)
            work_intel.upsert_entity_fts(
                project_id=str(entity.project_id),
                entity_id=str(entity.id),
                entity_external_id=entity.external_id,
                title=entity.title,
                body=entity.body_raw,
                derived=None,
            )
        except Exception as exc:
            logger.warning("grafana.webhook.indexing_failed", error=str(exc))
