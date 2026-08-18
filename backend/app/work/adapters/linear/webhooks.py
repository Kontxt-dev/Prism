"""Linear webhook handler (best-effort issue create/update/remove)."""

from __future__ import annotations

import hashlib
import hmac
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.logging import get_logger
from app.repositories.work_repository import ProjectBindingRepository, WorkEntityRepository
from app.work.adapters.linear.normalizer import LinearNormalizer
from app.work.sync_orchestrator import SyncOrchestrator

logger = get_logger(__name__)


class LinearWebhookHandler:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._bindings = ProjectBindingRepository(session)
        self._entities = WorkEntityRepository(session)
        self._normalizer = LinearNormalizer()

    def verify_signature(self, body: bytes, signature: str | None) -> bool:
        secret = settings.linear_webhook_secret
        if not secret:
            return False
        if not signature:
            return False
        expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, signature)

    async def handle(self, payload: dict[str, Any]) -> dict[str, Any]:
        action = str(payload.get("action") or "").lower()
        data = payload.get("data") or {}
        org_id = str(payload.get("organizationId") or data.get("organizationId") or "")
        team_id = str(
            (data.get("teamId") or ((data.get("team") or {}).get("id")) or "")
        )

        bindings = await self._bindings.list_for_provider("linear")
        binding = None
        for b in bindings:
            meta = b.external_meta or {}
            if team_id and (
                b.external_resource_id == team_id
                or meta.get("team_id") == team_id
                or b.external_workspace_id == org_id
            ):
                binding = b
                break
        if binding is None and bindings:
            # Fallback: first linear binding for org
            for b in bindings:
                if org_id and b.external_workspace_id == org_id:
                    binding = b
                    break

        if binding is None:
            logger.warning("linear.webhook.no_binding", team_id=team_id, org_id=org_id)
            return {"handled": False, "reason": "no_binding"}

        if action in {"remove", "delete"}:
            ext_id = f"linear:{data.get('id')}"
            entity = await self._entities.get_by_external_id(binding.project_id, "linear", ext_id)
            if entity is not None:
                await self._entities.tombstone(entity.id)
            return {"handled": True, "action": "tombstone"}

        if action in {"create", "update"}:
            entity = self._normalizer.normalize_issue(data, team_id=team_id or binding.external_resource_id)
            orchestrator = SyncOrchestrator(self._session)
            await orchestrator.persist_normalized_entities(binding, [entity])
            return {"handled": True, "action": action, "external_id": entity.external_id}

        return {"handled": False, "reason": f"ignored_action:{action}"}
