"""Grafana unified-alerting webhook receiver (Prometheus rules via Grafana)."""

from __future__ import annotations

import hashlib
import hmac
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.enums import SyncStatus, WorkEntityType, WorkProvider
from app.core.logging import get_logger
from app.db.models.project import Project
from app.db.models.project_binding import ProjectBinding
from app.db.models.work_entity import WorkEntity
from app.repositories.work_repository import ProjectBindingRepository, WorkEntityRepository

logger = get_logger(__name__)


class GrafanaWebhookHandler:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._entities = WorkEntityRepository(session)
        self._bindings = ProjectBindingRepository(session)

    def verify_signature(self, authorization_header: str | None) -> bool:
        secret = settings.grafana_webhook_secret
        if not secret:
            logger.warning("grafana.webhook.secret_missing")
            return False

        if not authorization_header:
            return False

        # Grafana contact points use:
        #   Authentication Header Scheme = Bearer (default)
        #   Authentication Header Credentials = <secret only>
        # which sends: Authorization: Bearer <secret>
        # Tolerate raw secret, case variants, and accidental "Bearer Bearer …".
        token = authorization_header.strip()
        while token.lower().startswith("bearer "):
            token = token[7:].strip()
        expected = secret.strip().strip('"').strip("'")
        if not token or not expected:
            return False
        return hmac.compare_digest(expected, token)

    def _labels(self, payload: dict[str, Any]) -> dict[str, str]:
        out: dict[str, str] = {}
        for key in ("commonLabels", "groupLabels", "labels"):
            raw = payload.get(key)
            if isinstance(raw, dict):
                for k, v in raw.items():
                    if v is not None:
                        out[str(k)] = str(v)
        alerts = payload.get("alerts")
        if isinstance(alerts, list):
            for alert in alerts[:5]:
                if not isinstance(alert, dict):
                    continue
                labels = alert.get("labels")
                if isinstance(labels, dict):
                    for k, v in labels.items():
                        if v is not None and str(k) not in out:
                            out[str(k)] = str(v)
        return out

    async def resolve_project_ids(
        self,
        payload: dict[str, Any],
        *,
        project_id: UUID | None = None,
    ) -> list[UUID]:
        """Route alerts to bound projects (multi-project fan-out when unbound)."""
        if project_id is not None:
            return [project_id]

        labels = self._labels(payload)
        for key in ("prism_project_id", "project_id", "prism_project"):
            raw = labels.get(key) or payload.get(key)
            if not raw:
                continue
            try:
                return [UUID(str(raw))]
            except ValueError:
                # Treat as project name.
                stmt = select(Project).where(Project.name == str(raw)).limit(1)
                res = await self._session.execute(stmt)
                project = res.scalar_one_or_none()
                if project:
                    return [project.id]

        # Prefer projects with an active Grafana binding.
        grafana_bindings = await self._bindings.list_for_provider(WorkProvider.GRAFANA.value)
        bound_ids = [b.project_id for b in grafana_bindings if b.is_active]
        # Dedupe preserving order
        seen: set[UUID] = set()
        ordered: list[UUID] = []
        for pid in bound_ids:
            if pid not in seen:
                seen.add(pid)
                ordered.append(pid)
        if ordered:
            return ordered

        # Legacy fallback: first project in the workspace.
        stmt = select(Project).limit(1)
        res = await self._session.execute(stmt)
        project = res.scalar_one_or_none()
        return [project.id] if project else []

    async def handle_event(
        self,
        payload: dict[str, Any],
        *,
        project_id: UUID | None = None,
    ) -> dict[str, Any]:
        logger.info(
            "grafana.webhook.received",
            title=payload.get("title"),
            rule_name=payload.get("ruleName") or payload.get("rule_name"),
            state=payload.get("state") or payload.get("status"),
        )

        rule_id = str(
            payload.get("ruleId")
            or payload.get("fingerprint")
            or payload.get("ruleName")
            or payload.get("rule_name")
            or payload.get("title")
            or "grafana_alert"
        )
        rule_name = (
            payload.get("ruleName")
            or payload.get("rule_name")
            or payload.get("title")
            or "Grafana Alert"
        )
        # Unified alerting uses status=firing|resolved; legacy uses state.
        state = str(
            payload.get("state")
            or payload.get("status")
            or "alerting"
        ).lower()
        if state == "firing":
            state = "alerting"
        message = payload.get("message") or payload.get("description") or ""
        dashboard_url = (
            payload.get("dashboardURL")
            or payload.get("dashboardUrl")
            or payload.get("dashboard_url")
            or ""
        )
        panel_url = (
            payload.get("panelURL")
            or payload.get("panelUrl")
            or payload.get("panel_url")
            or ""
        )
        eval_matches = payload.get("evalMatches") or payload.get("values") or []
        labels = self._labels(payload)

        matches_summary = "\n".join(
            f"- {m.get('metric', 'metric')}: {m.get('value', '')}"
            for m in eval_matches
            if isinstance(m, dict)
        )
        body = f"State: {state.upper()}\nMessage: {message}\n"
        if labels:
            label_line = ", ".join(f"{k}={v}" for k, v in sorted(labels.items())[:12])
            body += f"Labels: {label_line}\n"
        if matches_summary:
            body += f"\nEvaluation Matches:\n{matches_summary}"
        if dashboard_url:
            body += f"\nDashboard: {dashboard_url}"
        if panel_url:
            body += f"\nPanel: {panel_url}"

        from app.work.observability.alert_warm import (
            after_alert_ingested,
            extract_service_from_alert,
        )

        project_ids = await self.resolve_project_ids(payload, project_id=project_id)
        processed = 0
        warm_traces: list[dict[str, Any]] = []
        service = extract_service_from_alert(labels=labels, payload=payload)
        for pid in project_ids:
            await self._upsert_alert(
                project_id=pid,
                rule_id=rule_id,
                rule_name=str(rule_name),
                state=state,
                body=body,
                dashboard_url=str(dashboard_url),
                panel_url=str(panel_url),
                eval_matches=eval_matches if isinstance(eval_matches, list) else [],
                labels=labels,
            )
            warm = await after_alert_ingested(
                self._session,
                pid,
                service=service,
                title=str(rule_name),
                provider=WorkProvider.GRAFANA.value,
                state=state,
            )
            warm_traces.append(warm)
            processed += 1

        logger.info(
            "grafana.webhook.processed",
            rule_name=rule_name,
            state=state,
            matches_count=len(eval_matches) if isinstance(eval_matches, list) else 0,
            dashboard_url=dashboard_url,
            project_count=processed,
            warm=warm_traces,
        )

        return {
            "status": "processed",
            "rule_name": rule_name,
            "state": state,
            "message": message,
            "dashboard_url": dashboard_url,
            "panel_url": panel_url,
            "project_ids": [str(p) for p in project_ids],
            "alert_warm": warm_traces,
        }

    async def _upsert_alert(
        self,
        *,
        project_id: UUID,
        rule_id: str,
        rule_name: str,
        state: str,
        body: str,
        dashboard_url: str,
        panel_url: str,
        eval_matches: list[Any],
        labels: dict[str, str],
    ) -> WorkEntity:
        body_hash = hashlib.sha256(body.encode("utf-8")).hexdigest()
        external_id = f"{rule_id}"
        existing = await self._entities.get_by_external_id(
            project_id, WorkProvider.GRAFANA.value, external_id
        )
        meta = {
            "rule_id": rule_id,
            "rule_name": rule_name,
            "state": state,
            "eval_matches": eval_matches,
            "dashboard_url": dashboard_url,
            "panel_url": panel_url,
            "labels": labels,
            "resolved": state in {"ok", "resolved", "normal"},
        }
        title_prefix = "[Grafana OK]" if meta["resolved"] else "[Grafana Alert]"
        title = f"{title_prefix} {rule_name}"

        if existing:
            existing.title = title
            existing.body_raw = body
            existing.status = state
            existing.external_url = dashboard_url or panel_url
            existing.content_hash = body_hash
            existing.metadata_json = meta
            existing.source_updated_at = datetime.now(UTC)
            entity = existing
        else:
            entity = WorkEntity(
                project_id=project_id,
                entity_type=WorkEntityType.ALERT.value,
                provider=WorkProvider.GRAFANA.value,
                external_id=external_id,
                title=title,
                body_raw=body,
                status=state,
                external_url=dashboard_url or panel_url,
                content_hash=body_hash,
                metadata_json=meta,
                source_updated_at=datetime.now(UTC),
            )
            await self._entities.upsert_entity(entity)

        # Ensure a grafana binding exists so chat metrics routing finds the project.
        bindings = await self._bindings.get_for_project(
            project_id, provider=WorkProvider.GRAFANA.value
        )
        if not bindings:
            proj = await self._session.get(Project, project_id)
            if proj is not None:
                await self._bindings.add(
                    ProjectBinding(
                        user_id=proj.user_id,
                        project_id=project_id,
                        provider=WorkProvider.GRAFANA.value,
                        external_workspace_id="grafana-webhook",
                        external_resource_id="alerts",
                        external_meta_json={"source": "webhook_auto"},
                        sync_status=SyncStatus.READY.value,
                    )
                )

        await self._session.flush()
        await self._index_alert(entity)
        return entity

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
