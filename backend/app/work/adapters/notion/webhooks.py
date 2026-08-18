"""Notion webhook handler for real-time updates."""

from __future__ import annotations

import hashlib
import hmac
from typing import Any

from app.config import settings
from app.core.exceptions import ForbiddenError
from app.core.logging import get_logger
from app.work.adapters.notion.normalizer import NotionNormalizer
from app.work.adapters.notion.service import NotionService
from app.work.sync_orchestrator import SyncOrchestrator

logger = get_logger(__name__)


class NotionWebhookHandler:
    """Handles Notion webhook events for real-time sync."""

    def __init__(
        self,
        *,
        notion_service: NotionService,
        normalizer: NotionNormalizer,
        orchestrator: SyncOrchestrator,
    ) -> None:
        self._notion = notion_service
        self._normalizer = normalizer
        self._orchestrator = orchestrator

    def verify_signature(self, raw_body: bytes, signature: str | None) -> bool:
        """Verify Notion webhook signature using HMAC SHA256.
        
        Args:
            raw_body: Raw request body bytes
            signature: Notion-Signature header value
            
        Returns:
            True if signature is valid
        """
        if not signature:
            return False
        
        secret = settings.notion_webhook_secret
        if not secret:
            logger.warning("webhook.notion.no_secret")
            return False
        
        # Notion uses sha256=<hex_digest> format
        expected_digest = hmac.new(
            secret.encode(),
            raw_body,
            hashlib.sha256
        ).hexdigest()
        expected_sig = f"sha256={expected_digest}"
        
        return hmac.compare_digest(expected_sig, signature)

    async def handle_event(
        self,
        payload: dict[str, Any],
        *,
        binding: Any,  # ProjectBinding
        user_id: str,
    ) -> None:
        """Handle a Notion webhook event.
        
        Args:
            payload: Webhook payload from Notion
            binding: Project binding for this webhook
            user_id: User who set up the binding
            
        Supported events:
        - page.created: New page created
        - page.updated: Page content/properties updated
        - page.deleted: Page deleted (tombstone)
        - data_source.content_updated: Database/content changed
        """
        event_type = payload.get("type")
        data = payload.get("data", {})
        page_id = data.get("id")
        
        if not page_id:
            logger.warning("webhook.notion.no_page_id", event_type=event_type)
            return
        
        logger.info(
            "webhook.notion.received",
            event_type=event_type,
            page_id=page_id,
            project_id=str(binding.project_id),
        )
        
        try:
            if event_type == "page.deleted":
                # Tombstone the page
                await self._orchestrator.tombstone_external_id(
                    binding, f"notion:{page_id}"
                )
                logger.info("webhook.notion.deleted", page_id=page_id)
                
            elif event_type in {"page.created", "page.updated", "data_source.content_updated"}:
                # Hot path: fetch fresh page + blocks and persist inline
                page = await self._notion.fetch_page(user_id, page_id)
                blocks = await self._notion.fetch_page_content(user_id, page_id)
                
                # Determine if this is a work_item based on binding config
                external_meta = binding.external_meta_json or {}
                work_databases = set(external_meta.get("notion_work_databases", []))
                parent_db_id = page.get("parent", {}).get("database_id")
                as_work_item = parent_db_id in work_databases if parent_db_id else False
                
                workspace_id = external_meta.get("workspace_id", "unknown")
                normalized = self._normalizer.normalize_page(
                    page,
                    blocks=blocks,
                    workspace_id=workspace_id,
                    as_work_item=as_work_item,
                )
                
                # Persist (will trigger enrichment + linking in pass 2)
                await self._orchestrator.persist_normalized_entities(binding, [normalized])
                logger.info(
                    "webhook.notion.synced",
                    page_id=page_id,
                    entity_type=normalized.entity_type,
                    title=normalized.title,
                )
            else:
                logger.info("webhook.notion.unhandled_event", event_type=event_type)
                
        except Exception as exc:
            logger.error(
                "webhook.notion.handle_failed",
                event_type=event_type,
                page_id=page_id,
                error=str(exc),
            )
            raise
