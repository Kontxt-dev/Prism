from __future__ import annotations

import json
import secrets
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
from app.work.adapters.slack.normalizer import SlackNormalizer

logger = get_logger(__name__)

SLACK_AUTHORIZE_URL = "https://slack.com/oauth/v2/authorize"
SLACK_TOKEN_URL = "https://slack.com/api/oauth.v2.access"
SLACK_API_BASE = "https://slack.com/api"
OAUTH_STATE_TTL_SEC = 600
_PAGE_SIZE = 200
_MIN_THREAD_BODY_CHARS = 40  # structural guard against tiny/near-empty threads winning ranking


def _auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


class SlackService:
    """OAuth + channel/thread discovery/fetch for Slack, mirroring the shape
    of NotionService (app/work/adapters/notion/service.py). One OAuth
    connection == one workspace (Slack "team"), same as Notion. Slack tokens
    are long-lived bot tokens (no refresh flow needed for the standard OAuth
    v2 install flow used here).
    """

    provider = "slack"

    def __init__(self, oauth_repo: OAuthConnectionRepository) -> None:
        self._oauth = oauth_repo
        self._normalizer = SlackNormalizer()

    def is_configured(self) -> bool:
        return bool(settings.slack_client_id and settings.slack_client_secret)

    async def create_authorize_url(self, user_id: UUID) -> str:
        if not self.is_configured():
            raise ValidationError("Slack OAuth is not configured on this server")
        state = secrets.token_urlsafe(24)
        redis = get_redis()
        await redis.setex(
            f"slack:oauth:state:{state}",
            OAUTH_STATE_TTL_SEC,
            json.dumps({"user_id": str(user_id)}),
        )
        params = {
            "client_id": settings.slack_client_id,
            "scope": settings.slack_oauth_scopes,
            "redirect_uri": f"{settings.api_base_url}/api/v1/connectors/slack/callback",
            "state": state,
        }
        return f"{SLACK_AUTHORIZE_URL}?{urlencode(params)}"

    async def consume_oauth_state(self, state: str) -> UUID:
        redis = get_redis()
        raw = await redis.get(f"slack:oauth:state:{state}")
        if raw is None:
            raise ValidationError("OAuth state is invalid or expired")
        payload = json.loads(raw)
        return UUID(payload["user_id"])

    async def exchange_code(self, *, user_id: UUID, code: str, state: str) -> OAuthConnection:
        redis = get_redis()
        raw = await redis.getdel(f"slack:oauth:state:{state}")
        if raw is None:
            raise ValidationError("OAuth state is invalid or expired")
        payload = json.loads(raw)
        if UUID(payload["user_id"]) != user_id:
            raise ValidationError("OAuth state does not match the current user")

        async with httpx.AsyncClient(timeout=30) as client:
            token_resp = await client.post(
                SLACK_TOKEN_URL,
                data={
                    "client_id": settings.slack_client_id,
                    "client_secret": settings.slack_client_secret,
                    "code": code,
                    "redirect_uri": f"{settings.api_base_url}/api/v1/connectors/slack/callback",
                },
            )
            token_data = token_resp.json()
            if token_resp.status_code >= 300 or not token_data.get("ok"):
                raise ValidationError(
                    f"Slack token exchange failed: {token_data.get('error') or token_resp.text[:200]}"
                )
            access_token = token_data.get("access_token")
            if not access_token:
                raise ValidationError("Slack did not return an access token")

        team = token_data.get("team") or {}
        authed_user = token_data.get("authed_user") or {}

        connection = OAuthConnection(
            user_id=user_id,
            provider="slack",
            access_token_enc=encrypt_secret(access_token),
            refresh_token_enc=None,
            scopes=token_data.get("scope"),
            external_login=team.get("name"),
            external_user_id=authed_user.get("id"),
            provider_account_id=team.get("id"),
            token_expires_at=None,
        )
        saved = await self._oauth.upsert_connection(connection)
        logger.info("slack.connected", user_id=str(user_id), workspace=team.get("name"))
        return saved

    async def disconnect(self, user_id: UUID) -> None:
        await self._oauth.deactivate(user_id, "slack")

    async def get_connection(self, user_id: UUID) -> OAuthConnection | None:
        return await self._oauth.get_by_provider(user_id, "slack")

    async def _ensure_token(self, user_id: UUID) -> str:
        conn = await self.get_connection(user_id)
        if conn is None:
            raise NotFoundError("SlackConnection", str(user_id))
        return decrypt_secret(conn.access_token_enc)

    async def list_workspaces(self, user_id: UUID) -> list[dict[str, Any]]:
        """One OAuth connection == one workspace for Slack, same shape as
        `NotionService.list_workspaces` — kept as a list for API-shape
        symmetry with the other connectors."""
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

    async def _get(
        self, token: str, endpoint: str, *, params: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.get(
                f"{SLACK_API_BASE}/{endpoint}", params=params, headers=_auth_headers(token)
            )
            data = resp.json()
            if resp.status_code >= 300 or not data.get("ok"):
                raise ValidationError(
                    f"Slack {endpoint} failed: {data.get('error') or resp.text[:200]}"
                )
            return data

    async def list_channels(self, user_id: UUID) -> list[dict[str, Any]]:
        token = await self._ensure_token(user_id)
        channels: list[dict[str, Any]] = []
        cursor: str | None = None
        while True:
            params: dict[str, Any] = {
                "types": "public_channel,private_channel",
                "limit": _PAGE_SIZE,
                "exclude_archived": "true",
            }
            if cursor:
                params["cursor"] = cursor
            data = await self._get(token, "conversations.list", params=params)
            channels.extend(data.get("channels") or [])
            cursor = (data.get("response_metadata") or {}).get("next_cursor")
            if not cursor:
                break
        return [
            {
                "id": ch.get("id"),
                "name": ch.get("name"),
                "is_private": ch.get("is_private", False),
                "is_member": ch.get("is_member", False),
            }
            for ch in channels
        ]

    async def _fetch_user_names(self, token: str) -> dict[str, str]:
        names: dict[str, str] = {}
        cursor: str | None = None
        while True:
            params: dict[str, Any] = {"limit": _PAGE_SIZE}
            if cursor:
                params["cursor"] = cursor
            try:
                data = await self._get(token, "users.list", params=params)
            except ValidationError:
                break
            for member in data.get("members") or []:
                display = (member.get("profile") or {}).get("display_name") or member.get(
                    "real_name"
                )
                if display:
                    names[member.get("id")] = display
            cursor = (data.get("response_metadata") or {}).get("next_cursor")
            if not cursor:
                break
        return names

    async def fetch_thread_replies(
        self, user_id: UUID, *, channel_id: str, thread_ts: str
    ) -> list[dict[str, Any]]:
        token = await self._ensure_token(user_id)
        replies: list[dict[str, Any]] = []
        cursor: str | None = None
        while True:
            params: dict[str, Any] = {
                "channel": channel_id,
                "ts": thread_ts,
                "limit": _PAGE_SIZE,
            }
            if cursor:
                params["cursor"] = cursor
            data = await self._get(token, "conversations.replies", params=params)
            messages = data.get("messages") or []
            # First message in a replies call is always the parent itself.
            replies.extend(m for m in messages if m.get("ts") != thread_ts)
            cursor = (data.get("response_metadata") or {}).get("next_cursor")
            if not cursor:
                break
        return replies

    async def fetch_changes(
        self,
        user_id: UUID,
        *,
        workspace_id: str,
        channel_id: str,
        cursor: str | None,
        cold: bool = False,
    ) -> tuple[list[NormalizedWorkEntity], str | None]:
        """Incremental sync via Slack's real server-side `oldest` filter on
        `conversations.history` (unlike Notion, which only supports sorting —
        verified against Slack's documented behavior, not assumed, following
        the discipline established after the Jira JQL-cursor bug earlier
        this session). One binding == one channel, mirroring how Jira
        bindings are scoped per-project rather than per-whole-site — lets a
        user opt a project into specific Slack channels incrementally.
        """
        token = await self._ensure_token(user_id)
        user_names = await self._fetch_user_names(token)

        channel_meta = await self._get(token, "conversations.info", params={"channel": channel_id})
        channel_name = (channel_meta.get("channel") or {}).get("name") or channel_id

        entities: list[NormalizedWorkEntity] = []
        latest_seen: str | None = cursor
        history_cursor: str | None = None
        while True:
            params: dict[str, Any] = {"channel": channel_id, "limit": _PAGE_SIZE}
            if cursor and not cold:
                params["oldest"] = cursor
            if history_cursor:
                params["cursor"] = history_cursor
            data = await self._get(token, "conversations.history", params=params)
            messages = data.get("messages") or []

            for message in messages:
                message_ts = message.get("ts") or ""
                if latest_seen is None or message_ts > latest_seen:
                    latest_seen = message_ts
                if not message.get("reply_count"):
                    continue  # standalone (non-threaded) messages are skipped for v1

                replies = await self.fetch_thread_replies(
                    user_id, channel_id=channel_id, thread_ts=message_ts
                )
                entity = self._normalizer.normalize_thread(
                    message,
                    replies,
                    channel_id=channel_id,
                    channel_name=channel_name,
                    workspace_id=workspace_id,
                    user_names=user_names,
                )
                if len(entity.body_raw or "") < _MIN_THREAD_BODY_CHARS:
                    continue  # structural guard against tiny/noisy threads
                entities.append(entity)

            history_cursor = (data.get("response_metadata") or {}).get("next_cursor")
            if not history_cursor:
                break

        return entities, latest_seen
