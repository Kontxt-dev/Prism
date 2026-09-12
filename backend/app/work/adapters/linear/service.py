"""Linear GraphQL work adapter — OAuth, fetch, normalize."""

from __future__ import annotations

import json
import secrets
from typing import Any
from urllib.parse import urlencode
from uuid import UUID

import httpx

from app.config import settings
from app.core.exceptions import ValidationError
from app.core.logging import get_logger
from app.core.token_crypto import decrypt_secret, encrypt_secret
from app.db.models.oauth_connection import OAuthConnection
from app.infrastructure.redis_client import get_redis
from app.repositories.oauth_connection_repository import OAuthConnectionRepository
from app.work.adapters.base import NormalizedWorkEntity
from app.work.adapters.linear.normalizer import LinearNormalizer

logger = get_logger(__name__)

LINEAR_AUTH_URL = "https://linear.app/oauth/authorize"
LINEAR_TOKEN_URL = "https://api.linear.app/oauth/token"
LINEAR_GRAPHQL = "https://api.linear.app/graphql"
OAUTH_STATE_TTL_SEC = 600


class LinearService:
    def __init__(self, oauth_repo: OAuthConnectionRepository) -> None:
        self._oauth = oauth_repo
        self._normalizer = LinearNormalizer()

    def is_configured(self) -> bool:
        return bool(settings.linear_client_id and settings.linear_client_secret)

    async def create_authorize_url(self, user_id: UUID) -> str:
        if not self.is_configured():
            raise ValidationError("Linear OAuth is not configured")
        state = secrets.token_urlsafe(24)
        redis = get_redis()
        await redis.setex(
            f"linear:oauth:state:{state}",
            OAUTH_STATE_TTL_SEC,
            json.dumps({"user_id": str(user_id)}),
        )
        params = {
            "client_id": settings.linear_client_id,
            "redirect_uri": f"{settings.api_base_url}/api/v1/connectors/linear/callback",
            "response_type": "code",
            "scope": settings.linear_oauth_scopes,
            "state": state,
            "actor": "user",
        }
        return f"{LINEAR_AUTH_URL}?{urlencode(params)}"

    async def consume_oauth_state(self, state: str) -> UUID:
        redis = get_redis()
        raw = await redis.get(f"linear:oauth:state:{state}")
        if raw is None:
            raise ValidationError("OAuth state is invalid or expired")
        payload = json.loads(raw)
        return UUID(payload["user_id"])

    async def exchange_code(self, *, user_id: UUID, code: str, state: str) -> OAuthConnection:
        redis = get_redis()
        raw = await redis.getdel(f"linear:oauth:state:{state}")
        if raw is None:
            raise ValidationError("OAuth state is invalid or expired")
        payload = json.loads(raw)
        if UUID(payload["user_id"]) != user_id:
            raise ValidationError("OAuth state does not match the current user")

        async with httpx.AsyncClient(timeout=30) as client:
            token_resp = await client.post(
                LINEAR_TOKEN_URL,
                data={
                    "client_id": settings.linear_client_id,
                    "client_secret": settings.linear_client_secret,
                    "code": code,
                    "redirect_uri": f"{settings.api_base_url}/api/v1/connectors/linear/callback",
                    "grant_type": "authorization_code",
                },
                headers={"Accept": "application/json"},
            )
            if token_resp.status_code >= 300:
                raise ValidationError("Linear token exchange failed")
            token_data = token_resp.json()
            access_token = token_data.get("access_token")
            if not access_token:
                raise ValidationError("Linear did not return an access token")

            viewer = await self._graphql(
                access_token,
                "{ viewer { id name email } }",
            )
            viewer_data = ((viewer.get("data") or {}).get("viewer")) or {}

        connection = OAuthConnection(
            user_id=user_id,
            provider="linear",
            access_token_enc=encrypt_secret(access_token),
            refresh_token_enc=(
                encrypt_secret(token_data["refresh_token"])
                if token_data.get("refresh_token")
                else None
            ),
            scopes=token_data.get("scope") or settings.linear_oauth_scopes,
            external_login=viewer_data.get("email") or viewer_data.get("name"),
            external_user_id=viewer_data.get("id"),
            is_active=True,
            connected_by_user_id=user_id,
        )
        await self._oauth.attach_organization(connection, user_id)
        return await self._oauth.upsert_connection(connection)

    async def _access_token(self, user_id: UUID) -> str:
        conn = await self.get_connection(user_id)
        if conn is None or not conn.is_active:
            raise ValidationError("Linear is not connected")
        return decrypt_secret(conn.access_token_enc)

    async def get_connection(self, user_id: UUID) -> OAuthConnection | None:
        return await self._oauth.get_for_user_or_org(user_id, "linear")

    async def disconnect(self, user_id: UUID) -> None:
        await self._oauth.deactivate(user_id, "linear")

    async def _graphql(self, token: str, query: str, variables: dict | None = None) -> dict:
        async with httpx.AsyncClient(timeout=45) as client:
            resp = await client.post(
                LINEAR_GRAPHQL,
                headers={
                    "Authorization": token,
                    "Content-Type": "application/json",
                },
                json={"query": query, "variables": variables or {}},
            )
            if resp.status_code == 429:
                raise ValidationError("Linear rate limit exceeded")
            if resp.status_code >= 300:
                raise ValidationError(f"Linear GraphQL failed: {resp.status_code}")
            data = resp.json()
            if data.get("errors"):
                logger.warning("linear.graphql_errors", errors=data["errors"][:3])
            return data

    async def list_teams(self, user_id: UUID) -> list[dict[str, Any]]:
        token = await self._access_token(user_id)
        data = await self._graphql(
            token,
            "{ teams { nodes { id key name } } }",
        )
        nodes = (((data.get("data") or {}).get("teams") or {}).get("nodes")) or []
        return [{"id": n.get("id"), "key": n.get("key"), "name": n.get("name")} for n in nodes]

    async def fetch_changes(
        self,
        user_id: UUID,
        *,
        team_id: str,
        cursor: str | None = None,
        cold: bool = False,
    ) -> tuple[list[NormalizedWorkEntity], str | None]:
        """Fetch issues for a Linear team. Returns (entities, new_cursor)."""
        token = await self._access_token(user_id)
        entities: list[NormalizedWorkEntity] = []
        after: str | None = None
        latest: str | None = cursor
        page_size = 50
        max_pages = 40 if cold else 10

        query = """
        query Issues($teamId: String!, $first: Int!, $after: String) {
          team(id: $teamId) {
            issues(
              first: $first
              after: $after
              orderBy: updatedAt
            ) {
              nodes {
                id
                identifier
                title
                description
                url
                priority
                updatedAt
                createdAt
                state { name type }
                assignee { name email }
                labels { nodes { name } }
                parent { id identifier }
              }
              pageInfo { hasNextPage endCursor }
            }
          }
        }
        """

        for _ in range(max_pages):
            data = await self._graphql(
                token,
                query,
                {"teamId": team_id, "first": page_size, "after": after},
            )
            team = ((data.get("data") or {}).get("team")) or {}
            issues = team.get("issues") or {}
            nodes = issues.get("nodes") or []
            if not nodes:
                break
            for node in nodes:
                updated = node.get("updatedAt") or ""
                if not cold and cursor and updated and updated <= cursor:
                    return entities, latest
                entities.append(self._normalizer.normalize_issue(node, team_id=team_id))
                if updated and (latest is None or updated > latest):
                    latest = updated
            page_info = issues.get("pageInfo") or {}
            if not page_info.get("hasNextPage"):
                break
            after = page_info.get("endCursor")
            if not after:
                break

        return entities, latest
