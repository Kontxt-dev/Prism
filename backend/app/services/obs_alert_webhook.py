"""Splunk / Kibana alert webhooks → ALERT work entities (mirror Grafana)."""

from __future__ import annotations

import hashlib
import hmac
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.enums import WorkEntityType, WorkProvider
from app.core.logging import get_logger
from app.db.models.project import Project
from app.db.models.project_binding import ProjectBinding
from app.repositories.work_repository import ProjectBindingRepository
from app.work.adapters.base import NormalizedWorkEntity
from app.work.sync_orchestrator import SyncOrchestrator

logger = get_logger(__name__)


def verify_obs_webhook_signature(
    provider: str, header_value: str | None, *, raw_body: bytes = b""
) -> bool:
    if provider == WorkProvider.SPLUNK.value:
        secret = (settings.splunk_webhook_secret or "").strip()
    else:
        secret = (settings.kibana_webhook_secret or "").strip()
    if not secret:
        logger.warning("obs.webhook.secret_missing", provider=provider)
        return False
    if not header_value:
        return False
    token = header_value.removeprefix("Bearer ").strip()
    if hmac.compare_digest(token, secret):
        return True
    if header_value.startswith("sha256=") and raw_body:
        digest = hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
        return hmac.compare_digest(header_value, f"sha256={digest}")
    return False


class ObsAlertWebhookHandler:
    def __init__(self, session: AsyncSession, *, provider: str) -> None:
        self._session = session
        self._provider = provider
        self._bindings = ProjectBindingRepository(session)

    def verify_signature(self, header_value: str | None, *, raw_body: bytes = b"") -> bool:
        return verify_obs_webhook_signature(
            self._provider, header_value, raw_body=raw_body
        )

    async def route_projects(self, project_id: UUID | None) -> list[UUID]:
        if project_id is not None:
            return [project_id]
        bindings = await self._bindings.list_for_provider(self._provider)
        ordered: list[UUID] = []
        seen: set[UUID] = set()
        for b in bindings:
            if b.is_active and b.project_id not in seen:
                seen.add(b.project_id)
                ordered.append(b.project_id)
        if ordered:
            return ordered
        res = await self._session.execute(select(Project).limit(1))
        project = res.scalar_one_or_none()
        return [project.id] if project else []

    async def handle_event(
        self,
        payload: dict[str, Any],
        *,
        project_id: UUID | None = None,
    ) -> dict[str, Any]:
        from app.work.observability.alert_warm import (
            after_alert_ingested,
            extract_service_from_alert,
        )

        projects = await self.route_projects(project_id)
        created = 0
        warm_traces: list[dict[str, Any]] = []
        for pid in projects:
            binding = await self._pick_binding(pid)
            if binding is None:
                continue
            entity = self._normalize_alert(payload, binding=binding)
            await SyncOrchestrator(self._session).persist_normalized_entities(
                binding, [entity], reconcile_tombstones=False
            )
            created += 1
            service = extract_service_from_alert(
                payload=payload,
                metadata=entity.metadata_json,
                default=(binding.external_meta_json or {}).get("default_service"),
            )
            warm = await after_alert_ingested(
                self._session,
                pid,
                service=service,
                title=entity.title,
                provider=self._provider,
                state=str(entity.status or "firing"),
            )
            warm_traces.append(warm)
        logger.info(
            "obs.webhook.processed",
            provider=self._provider,
            projects=len(projects),
            created=created,
            warm=warm_traces,
        )
        return {
            "status": "ok",
            "created": created,
            "projects": [str(p) for p in projects],
            "alert_warm": warm_traces,
        }

    async def _pick_binding(self, project_id: UUID) -> ProjectBinding | None:
        rows = await self._bindings.get_for_project(project_id, provider=self._provider)
        active = [b for b in rows if b.is_active]
        return active[0] if active else None

    def _normalize_alert(
        self, payload: dict[str, Any], *, binding: ProjectBinding
    ) -> NormalizedWorkEntity:
        title = str(
            payload.get("search_name")
            or payload.get("rule_name")
            or payload.get("ruleName")
            or payload.get("title")
            or payload.get("name")
            or f"{self._provider} alert"
        )[:500]
        sid = str(
            payload.get("sid")
            or payload.get("fingerprint")
            or payload.get("ruleId")
            or payload.get("id")
            or title
        )
        result = payload.get("result") if isinstance(payload.get("result"), dict) else {}
        message = str(
            payload.get("message")
            or payload.get("description")
            or result.get("message")
            or ""
        )[:2000]
        service = str(
            result.get("service")
            or payload.get("service")
            or (binding.external_meta_json or {}).get("default_service")
            or "unknown"
        )
        body = "\n".join(
            [
                "Observability alert",
                f"Provider: {self._provider}",
                f"Title: {title}",
                f"Service: {service}",
                f"Message: {message}",
            ]
        )
        state = str(payload.get("status") or payload.get("state") or "firing").lower()
        return NormalizedWorkEntity(
            entity_type=WorkEntityType.ALERT.value,
            provider=self._provider,
            external_id=f"{self._provider}:alert:{sid}"[:240],
            title=title,
            body_raw=body,
            status=state,
            external_url=payload.get("results_link") or payload.get("url"),
            metadata_json={
                "catalog_kind": "alert",
                "service": service,
                "severity": payload.get("severity") or payload.get("priority"),
                "raw_keys": sorted(str(k) for k in payload.keys())[:40],
            },
            source_updated_at=datetime.now(UTC),
        )
