from __future__ import annotations

import base64
import json
import secrets
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlencode
from uuid import UUID

import httpx

from app.config import settings
from app.core.exceptions import NotFoundError, ValidationError
from app.core.logging import get_logger
from app.core.token_crypto import decrypt_secret, encrypt_secret
from app.db.models.oauth_connection import OAuthConnection
from app.infrastructure.redis_client import get_redis
from app.repositories.oauth_connection_repository import OAuthConnectionRepository
from app.work.adapters.base import NormalizedWorkEntity
from app.work.adapters.notion.normalizer import NotionNormalizer, _page_title

logger = get_logger(__name__)

NOTION_AUTHORIZE_URL = "https://api.notion.com/v1/oauth/authorize"
NOTION_TOKEN_URL = "https://api.notion.com/v1/oauth/token"
NOTION_API_BASE = "https://api.notion.com/v1"
NOTION_VERSION = "2022-06-28"
OAUTH_STATE_TTL_SEC = 600
_PAGE_SIZE = 100
_MAX_BLOCK_DEPTH = 6  # guard against pathological recursion, not a normal-content limit


def _auth_headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Notion-Version": NOTION_VERSION,
        "Content-Type": "application/json",
    }


class NotionService:
    """OAuth + page discovery/fetch for Notion, mirroring the shape of
    JiraService (app/work/adapters/jira/service.py) so it plugs into the
    same binding/sync infrastructure. Notion's OAuth model is simpler than
    Jira's: one connection == one workspace (selected by the user during the
    consent screen), no separate site/cloud-id concept, and standard
    integration tokens do not expire — so there is no refresh-token flow
    here, unlike Jira.
    """

    provider = "notion"

    def __init__(self, oauth_repo: OAuthConnectionRepository) -> None:
        self._oauth = oauth_repo
        self._normalizer = NotionNormalizer()

    def is_configured(self) -> bool:
        return bool(settings.notion_client_id and settings.notion_client_secret)

    async def create_authorize_url(self, user_id: UUID) -> str:
        if not self.is_configured():
            raise ValidationError("Notion OAuth is not configured on this server")
        state = secrets.token_urlsafe(24)
        redis = get_redis()
        await redis.setex(
            f"notion:oauth:state:{state}",
            OAUTH_STATE_TTL_SEC,
            json.dumps({"user_id": str(user_id)}),
        )
        params = {
            "client_id": settings.notion_client_id,
            "response_type": "code",
            "owner": "user",
            "redirect_uri": f"{settings.api_base_url}/api/v1/connectors/notion/callback",
            "state": state,
        }
        return f"{NOTION_AUTHORIZE_URL}?{urlencode(params)}"

    async def consume_oauth_state(self, state: str) -> UUID:
        redis = get_redis()
        raw = await redis.get(f"notion:oauth:state:{state}")
        if raw is None:
            raise ValidationError("OAuth state is invalid or expired")
        payload = json.loads(raw)
        return UUID(payload["user_id"])

    async def exchange_code(self, *, user_id: UUID, code: str, state: str) -> OAuthConnection:
        redis = get_redis()
        raw = await redis.getdel(f"notion:oauth:state:{state}")
        if raw is None:
            raise ValidationError("OAuth state is invalid or expired")
        payload = json.loads(raw)
        if UUID(payload["user_id"]) != user_id:
            raise ValidationError("OAuth state does not match the current user")

        basic = base64.b64encode(
            f"{settings.notion_client_id}:{settings.notion_client_secret}".encode()
        ).decode()

        async with httpx.AsyncClient(timeout=30) as client:
            token_resp = await client.post(
                NOTION_TOKEN_URL,
                json={
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": f"{settings.api_base_url}/api/v1/connectors/notion/callback",
                },
                headers={
                    "Authorization": f"Basic {basic}",
                    "Content-Type": "application/json",
                },
            )
            if token_resp.status_code >= 300:
                raise ValidationError(f"Notion token exchange failed: {token_resp.text[:200]}")
            token_data = token_resp.json()
            access_token = token_data.get("access_token")
            if not access_token:
                raise ValidationError("Notion did not return an access token")

        connection = OAuthConnection(
            user_id=user_id,
            provider="notion",
            access_token_enc=encrypt_secret(access_token),
            refresh_token_enc=None,
            scopes=None,
            external_login=token_data.get("workspace_name"),
            external_user_id=(token_data.get("owner") or {}).get("user", {}).get("id"),
            provider_account_id=token_data.get("workspace_id"),
            token_expires_at=None,
            connected_by_user_id=user_id,
        )
        await self._oauth.attach_organization(connection, user_id)
        saved = await self._oauth.upsert_connection(connection)
        logger.info(
            "notion.connected", user_id=str(user_id), workspace=token_data.get("workspace_name")
        )
        return saved

    async def disconnect(self, user_id: UUID) -> None:
        await self._oauth.deactivate(user_id, "notion")

    async def get_connection(self, user_id: UUID) -> OAuthConnection | None:
        return await self._oauth.get_for_user_or_org(user_id, "notion")

    async def _ensure_token(self, user_id: UUID) -> str:
        conn = await self.get_connection(user_id)
        if conn is None:
            raise NotFoundError("NotionConnection", str(user_id))
        return decrypt_secret(conn.access_token_enc)

    async def list_workspaces(self, user_id: UUID) -> list[dict[str, Any]]:
        """One OAuth connection == one workspace for Notion (chosen during
        the consent screen), unlike Jira's multi-site model — so this just
        reflects the single connected workspace back, kept as a list for
        API-shape symmetry with `JiraService.list_sites`."""
        conn = await self.get_connection(user_id)
        if conn is None:
            return []
        return [
            {
                "id": conn.provider_account_id,
                "name": conn.external_login,
                "url": None,
            }
        ]

    async def search_pages(
        self, user_id: UUID, *, start_cursor: str | None = None, page_size: int = _PAGE_SIZE
    ) -> dict[str, Any]:
        token = await self._ensure_token(user_id)
        body: dict[str, Any] = {
            "filter": {"value": "page", "property": "object"},
            "sort": {"direction": "descending", "timestamp": "last_edited_time"},
            "page_size": page_size,
        }
        if start_cursor:
            body["start_cursor"] = start_cursor
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.post(
                f"{NOTION_API_BASE}/search", json=body, headers=_auth_headers(token)
            )
            if resp.status_code >= 300:
                raise ValidationError(f"Notion search failed: {resp.text[:200]}")
            return resp.json()

    async def list_pages(self, user_id: UUID) -> list[dict[str, Any]]:
        data = await self.search_pages(user_id)
        return [
            {
                "id": row.get("id"),
                "title": _page_title(row),
                "url": row.get("url"),
                "last_edited_time": row.get("last_edited_time"),
            }
            for row in data.get("results") or []
        ]

    async def search_databases(
        self, user_id: UUID, *, start_cursor: str | None = None, page_size: int = _PAGE_SIZE
    ) -> dict[str, Any]:
        token = await self._ensure_token(user_id)
        body: dict[str, Any] = {
            "filter": {"value": "database", "property": "object"},
            "sort": {"direction": "descending", "timestamp": "last_edited_time"},
            "page_size": page_size,
        }
        if start_cursor:
            body["start_cursor"] = start_cursor
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.post(
                f"{NOTION_API_BASE}/search", json=body, headers=_auth_headers(token)
            )
            if resp.status_code >= 300:
                raise ValidationError(f"Notion database search failed: {resp.text[:200]}")
            return resp.json()

    async def list_databases(self, user_id: UUID) -> list[dict[str, Any]]:
        """List databases the integration can see (for work-item board selection)."""
        out: list[dict[str, Any]] = []
        start_cursor: str | None = None
        for _ in range(5):
            data = await self.search_databases(user_id, start_cursor=start_cursor)
            for row in data.get("results") or []:
                title_parts = row.get("title") or []
                title = "".join(
                    str(span.get("plain_text") or "") for span in title_parts if isinstance(span, dict)
                )
                if not title:
                    title = _page_title(row) or "Untitled database"
                out.append(
                    {
                        "id": row.get("id"),
                        "title": title,
                        "url": row.get("url"),
                    }
                )
            if not data.get("has_more") or not data.get("next_cursor"):
                break
            start_cursor = data["next_cursor"]
        return out

    async def _fetch_block_children(
        self, token: str, block_id: str, *, depth: int
    ) -> list[dict[str, Any]]:
        if depth > _MAX_BLOCK_DEPTH:
            return []
        blocks: list[dict[str, Any]] = []
        start_cursor: str | None = None
        async with httpx.AsyncClient(timeout=30) as client:
            while True:
                params: dict[str, Any] = {"page_size": _PAGE_SIZE}
                if start_cursor:
                    params["start_cursor"] = start_cursor
                resp = await client.get(
                    f"{NOTION_API_BASE}/blocks/{block_id}/children",
                    params=params,
                    headers=_auth_headers(token),
                )
                if resp.status_code >= 300:
                    logger.warning(
                        "notion.block_children_failed", block_id=block_id, status=resp.status_code
                    )
                    break
                data = resp.json()
                blocks.extend(data.get("results") or [])
                if not data.get("has_more") or not data.get("next_cursor"):
                    break
                start_cursor = data["next_cursor"]

        for block in blocks:
            if block.get("has_children"):
                block["children"] = await self._fetch_block_children(
                    token, block["id"], depth=depth + 1
                )
        return blocks

    async def fetch_page_content(self, user_id: UUID, page_id: str) -> list[dict[str, Any]]:
        token = await self._ensure_token(user_id)
        return await self._fetch_block_children(token, page_id, depth=0)

    async def fetch_page(self, user_id: UUID, page_id: str) -> dict[str, Any]:
        token = await self._ensure_token(user_id)
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.get(
                f"{NOTION_API_BASE}/pages/{page_id}", headers=_auth_headers(token)
            )
            if resp.status_code >= 300:
                raise ValidationError(f"Notion page fetch failed: {resp.text[:200]}")
            return resp.json()

    async def fetch_changes(
        self,
        user_id: UUID,
        *,
        workspace_id: str,
        cursor: str | None,
        cold: bool = False,
        work_database_ids: list[str] | None = None,
        on_progress: Callable[[int, int | None], Awaitable[None]] | None = None,
    ) -> tuple[list[NormalizedWorkEntity], str | None]:
        """Incremental sync via client-side timestamp comparison rather than
        a server-side date filter string — Notion's search API only supports
        *sorting* by last_edited_time, not filtering by it. Results come back
        sorted descending, so once a page's last_edited_time is older than
        the cursor we can stop paging early. Comparing parsed datetimes in
        Python (instead of constructing a date-literal string the API must
        parse, the way Jira's JQL cursor was built) avoids that entire class
        of "syntactically valid but silently matches nothing" bug.
        """
        cursor_dt: datetime | None = None
        if cursor and not cold:
            try:
                cursor_dt = datetime.fromisoformat(cursor.replace("Z", "+00:00"))
            except ValueError:
                cursor_dt = None

        work_dbs = {str(x) for x in (work_database_ids or []) if x}
        entities: list[NormalizedWorkEntity] = []
        latest_seen: str | None = cursor
        start_cursor: str | None = None
        while True:
            data = await self.search_pages(user_id, start_cursor=start_cursor)
            results = data.get("results") or []
            if not results:
                break

            stop = False
            for row in results:
                last_edited = row.get("last_edited_time")
                if latest_seen is None or (last_edited and last_edited > latest_seen):
                    latest_seen = last_edited
                if cursor_dt and last_edited:
                    try:
                        row_dt = datetime.fromisoformat(str(last_edited).replace("Z", "+00:00"))
                    except ValueError:
                        row_dt = None
                    if row_dt and row_dt <= cursor_dt:
                        stop = True
                        break

                page_id = row.get("id") or ""
                parent = row.get("parent") or {}
                parent_db = parent.get("database_id")
                # If work databases are configured, skip pages outside them.
                if work_dbs and parent_db and parent_db not in work_dbs:
                    continue
                as_work_item = bool(parent_db and parent_db in work_dbs) if work_dbs else False
                # When no DBs configured, still auto-detect database parents as work items
                # if they look like tracked boards (have Status property).
                if not work_dbs and parent_db:
                    props = row.get("properties") or {}
                    as_work_item = any(
                        str(k).lower() in {"status", "state", "assignee", "owner"}
                        for k in props.keys()
                    )

                blocks = await self.fetch_page_content(user_id, page_id)
                entities.append(
                    self._normalizer.normalize_page(
                        row,
                        blocks=blocks,
                        workspace_id=workspace_id,
                        as_work_item=as_work_item,
                    )
                )
                if on_progress:
                    await on_progress(len(entities), None)

            if stop or not data.get("has_more") or not data.get("next_cursor"):
                break
            start_cursor = data["next_cursor"]

        return entities, latest_seen
