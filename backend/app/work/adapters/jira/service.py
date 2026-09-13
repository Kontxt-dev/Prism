from __future__ import annotations

import json
import secrets
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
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
from app.work.adapters.jira.normalizer import JiraNormalizer, _adf_to_text

logger = get_logger(__name__)

ATLASSIAN_AUTH_URL = "https://auth.atlassian.com/authorize"
ATLASSIAN_TOKEN_URL = "https://auth.atlassian.com/oauth/token"
ATLASSIAN_RESOURCES_URL = "https://api.atlassian.com/oauth/token/accessible-resources"
ATLASSIAN_ME_URL = "https://api.atlassian.com/me"
OAUTH_STATE_TTL_SEC = 600

_ISSUE_FIELDS = [
    "summary",
    "description",
    "status",
    "issuetype",
    "priority",
    "assignee",
    "reporter",
    "labels",
    "components",
    "parent",
    "issuelinks",
    "updated",
    "created",
    "comment",
    "fixVersions",
    "versions",
    "attachment",
    "security",
]


async def _jira_request(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    headers: dict[str, str],
    params: dict[str, Any] | None = None,
    json_body: dict[str, Any] | None = None,
    max_retries: int = 3,
) -> httpx.Response:
    """HTTP helper with 429 Retry-After backoff."""
    import asyncio

    last: httpx.Response | None = None
    for attempt in range(max_retries):
        if method.upper() == "GET":
            last = await client.get(url, headers=headers, params=params)
        else:
            last = await client.post(url, headers=headers, params=params, json=json_body)
        if last.status_code != 429:
            return last
        retry_after = int(last.headers.get("Retry-After", 2 ** attempt))
        await asyncio.sleep(min(retry_after, 60))
    assert last is not None
    return last


class JiraService:
    provider = "jira"

    def __init__(self, oauth_repo: OAuthConnectionRepository) -> None:
        self._oauth = oauth_repo
        self._normalizer = JiraNormalizer()

    def is_configured(self) -> bool:
        return bool(settings.jira_client_id and settings.jira_client_secret)

    async def create_authorize_url(self, user_id: UUID) -> str:
        if not self.is_configured():
            raise ValidationError("Jira OAuth is not configured on this server")
        state = secrets.token_urlsafe(24)
        redis = get_redis()
        await redis.setex(
            f"jira:oauth:state:{state}",
            OAUTH_STATE_TTL_SEC,
            json.dumps({"user_id": str(user_id)}),
        )
        params = {
            "audience": "api.atlassian.com",
            "client_id": settings.jira_client_id,
            "scope": settings.jira_oauth_scopes,
            "redirect_uri": f"{settings.api_base_url}/api/v1/connectors/jira/callback",
            "state": state,
            "response_type": "code",
            "prompt": "consent",
        }
        return f"{ATLASSIAN_AUTH_URL}?{urlencode(params)}"

    async def consume_oauth_state(self, state: str) -> UUID:
        redis = get_redis()
        raw = await redis.get(f"jira:oauth:state:{state}")
        if raw is None:
            raise ValidationError("OAuth state is invalid or expired")
        payload = json.loads(raw)
        return UUID(payload["user_id"])

    async def exchange_code(self, *, user_id: UUID, code: str, state: str) -> OAuthConnection:
        redis = get_redis()
        raw = await redis.getdel(f"jira:oauth:state:{state}")
        if raw is None:
            raise ValidationError("OAuth state is invalid or expired")
        payload = json.loads(raw)
        if UUID(payload["user_id"]) != user_id:
            raise ValidationError("OAuth state does not match the current user")

        async with httpx.AsyncClient(timeout=30) as client:
            token_resp = await client.post(
                ATLASSIAN_TOKEN_URL,
                json={
                    "grant_type": "authorization_code",
                    "client_id": settings.jira_client_id,
                    "client_secret": settings.jira_client_secret,
                    "code": code,
                    "redirect_uri": f"{settings.api_base_url}/api/v1/connectors/jira/callback",
                },
            )
            if token_resp.status_code >= 300:
                raise ValidationError("Jira token exchange failed")
            token_data = token_resp.json()
            access_token = token_data.get("access_token")
            if not access_token:
                raise ValidationError("Jira did not return an access token")

            resources_resp = await client.get(
                ATLASSIAN_RESOURCES_URL,
                headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
            )
            resources = resources_resp.json() if resources_resp.status_code < 300 else []
            primary = resources[0] if resources else {}

            me_resp = await client.get(
                ATLASSIAN_ME_URL,
                headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
            )
            me_profile = me_resp.json() if me_resp.status_code < 300 else {}
            provider_account_id = me_profile.get("account_id")

        expires_at = None
        if token_data.get("expires_in"):
            expires_at = datetime.now(UTC) + timedelta(seconds=int(token_data["expires_in"]))

        connection = OAuthConnection(
            user_id=user_id,
            provider="jira",
            access_token_enc=encrypt_secret(access_token),
            refresh_token_enc=(
                encrypt_secret(token_data["refresh_token"])
                if token_data.get("refresh_token")
                else None
            ),
            scopes=settings.jira_oauth_scopes,
            external_login=primary.get("name"),
            external_user_id=primary.get("id"),
            provider_account_id=provider_account_id,
            token_expires_at=expires_at,
            connected_by_user_id=user_id,
        )
        await self._oauth.attach_organization(connection, user_id)
        saved = await self._oauth.upsert_connection(connection)
        logger.info("jira.connected", user_id=str(user_id), site=primary.get("name"))
        return saved

    async def disconnect(self, user_id: UUID) -> None:
        await self._oauth.deactivate(user_id, "jira")

    async def get_connection(self, user_id: UUID) -> OAuthConnection | None:
        return await self._oauth.get_for_user_or_org(user_id, "jira")

    async def _ensure_token(self, user_id: UUID) -> str:
        conn = await self.get_connection(user_id)
        if conn is None:
            raise NotFoundError("JiraConnection", str(user_id))

        if conn.token_expires_at and conn.refresh_token_enc:
            if conn.token_expires_at <= datetime.now(UTC) + timedelta(minutes=2):
                await self._refresh_token(conn)
        return decrypt_secret(conn.access_token_enc)

    async def _refresh_token(self, conn: OAuthConnection) -> None:
        if not conn.refresh_token_enc:
            return
        refresh_token = decrypt_secret(conn.refresh_token_enc)
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.post(
                ATLASSIAN_TOKEN_URL,
                json={
                    "grant_type": "refresh_token",
                    "client_id": settings.jira_client_id,
                    "client_secret": settings.jira_client_secret,
                    "refresh_token": refresh_token,
                },
            )
            if resp.status_code >= 300:
                logger.warning("jira.token_refresh_failed", user_id=str(conn.user_id), error=resp.text)
                raise ValidationError("Jira authentication expired or revoked. Please reconnect your Atlassian account in settings.")
            data = resp.json()
            conn.access_token_enc = encrypt_secret(data["access_token"])
            if data.get("refresh_token"):
                conn.refresh_token_enc = encrypt_secret(data["refresh_token"])
            if data.get("expires_in"):
                conn.token_expires_at = datetime.now(UTC) + timedelta(seconds=int(data["expires_in"]))
            await self._oauth.session.commit()

    async def list_sites(self, user_id: UUID) -> list[dict[str, Any]]:
        token = await self._ensure_token(user_id)
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.get(
                ATLASSIAN_RESOURCES_URL,
                headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            )
            if resp.status_code >= 300:
                raise ValidationError("Failed to list Atlassian sites")
            rows = resp.json()
        return [
            {
                "id": row["id"],
                "name": row.get("name"),
                "url": row.get("url"),
                "scopes": row.get("scopes") or [],
            }
            for row in rows
        ]

    async def list_projects(self, user_id: UUID, cloud_id: str) -> list[dict[str, Any]]:
        token = await self._ensure_token(user_id)
        url = f"https://api.atlassian.com/ex/jira/{cloud_id}/rest/api/3/project/search"
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.get(
                url,
                params={"maxResults": 50, "orderBy": "name"},
                headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            )
            if resp.status_code >= 300:
                raise ValidationError("Failed to list Jira projects")
            data = resp.json()
        return [
            {
                "id": row.get("id"),
                "key": row.get("key"),
                "name": row.get("name"),
                "project_type": row.get("projectTypeKey"),
            }
            for row in data.get("values") or []
        ]

    async def discover_field_ids(self, user_id: UUID, *, cloud_id: str) -> dict[str, str]:
        """Resolve Jira custom field IDs used during normalization."""
        token = await self._ensure_token(user_id)
        url = f"https://api.atlassian.com/ex/jira/{cloud_id}/rest/api/3/field"
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.get(
                url,
                headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            )
            if resp.status_code >= 300:
                logger.warning("jira.field_discovery_failed", status=resp.status_code)
                return {}
            rows = resp.json()
        field_ids: dict[str, str] = {}
        for row in rows:
            name = str(row.get("name") or "").strip().lower()
            field_id = row.get("id")
            if not field_id:
                continue
            if name == "sprint":
                field_ids["sprint_field_id"] = str(field_id)
            elif name == "rank":
                field_ids["rank_field_id"] = str(field_id)
        return field_ids

    async def fetch_issues(
        self,
        user_id: UUID,
        *,
        cloud_id: str,
        project_key: str,
        site_url: str,
        cursor: str | None,
        cold: bool = False,
        max_results: int = 50,
        sprint_field_id: str | None = None,
        on_progress: Callable[[int, int | None], Awaitable[None]] | None = None,
    ) -> tuple[list[Any], str | None]:
        token = await self._ensure_token(user_id)
        jql = f'project = "{project_key}"'
        if cursor and not cold:
            jql += f' AND updated >= "{self._format_jql_cursor(cursor)}"'
        jql += " ORDER BY updated ASC"

        next_page_token: str | None = None
        all_entities: list[Any] = []
        latest_cursor = cursor
        issues_fetched = 0

        async with httpx.AsyncClient(timeout=60) as client:
            while True:
                # /rest/api/3/search was removed by Atlassian (410 Gone) — the
                # replacement /search/jql endpoint uses token-based pagination
                # (nextPageToken/isLast), not startAt/total.
                api_url = f"https://api.atlassian.com/ex/jira/{cloud_id}/rest/api/3/search/jql"
                payload: dict[str, Any] = {
                    "jql": jql,
                    "maxResults": max_results,
                    "fields": list(_ISSUE_FIELDS)
                    + ([sprint_field_id] if sprint_field_id else []),
                }
                if next_page_token:
                    payload["nextPageToken"] = next_page_token
                resp = await _jira_request(
                    client,
                    "POST",
                    api_url,
                    headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
                    json_body=payload,
                )
                if resp.status_code >= 300:
                    raise ValidationError(f"Jira search failed: {resp.text[:200]}")

                data = resp.json()
                issues = data.get("issues") or []
                if not issues:
                    break

                import asyncio
                sem = asyncio.Semaphore(10)

                async def process_issue(issue_to_process: dict[str, Any]) -> list[Any]:
                    async with sem:
                        return await self._normalize_issue_bundle(
                            client,
                            token=token,
                            issue=issue_to_process,
                            cloud_id=cloud_id,
                            project_key=project_key,
                            site_url=site_url,
                            sprint_field_id=sprint_field_id,
                        )

                tasks = [process_issue(issue) for issue in issues]
                results = await asyncio.gather(*tasks)

                for issue, entities in zip(issues, results):
                    all_entities.extend(entities)
                    fields = issue.get("fields") or {}
                    updated = fields.get("updated")
                    if updated:
                        latest_cursor = updated

                issues_fetched += len(issues)
                if on_progress:
                    await on_progress(issues_fetched, None)

                next_page_token = data.get("nextPageToken")
                if data.get("isLast", not next_page_token) or not next_page_token:
                    break

        return all_entities, latest_cursor

    async def fetch_issue(
        self,
        user_id: UUID,
        *,
        cloud_id: str,
        project_key: str,
        site_url: str,
        issue_key: str,
        sprint_field_id: str | None = None,
    ) -> list[Any]:
        token = await self._ensure_token(user_id)
        api_url = f"https://api.atlassian.com/ex/jira/{cloud_id}/rest/api/3/issue/{issue_key}"
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.get(
                api_url,
                params={"fields": ",".join(_ISSUE_FIELDS)},
                headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            )
            if resp.status_code == 404:
                return []
            if resp.status_code >= 300:
                raise ValidationError(f"Jira issue fetch failed: {resp.text[:200]}")

            issue = resp.json()
            return await self._normalize_issue_bundle(
                client,
                token=token,
                issue=issue,
                cloud_id=cloud_id,
                project_key=project_key,
                site_url=site_url,
                sprint_field_id=sprint_field_id,
            )

    async def _normalize_issue_bundle(
        self,
        client: httpx.AsyncClient,
        *,
        token: str,
        issue: dict[str, Any],
        cloud_id: str,
        project_key: str,
        site_url: str,
        sprint_field_id: str | None = None,
    ) -> list[Any]:
        from app.work.confluence_fetcher import ConfluenceFetcher, extract_confluence_links

        issue_key = issue.get("key") or ""
        fields = issue.get("fields") or {}
        description = _adf_to_text(fields.get("description"))

        import asyncio
        changelog_task = self._fetch_changelog(client, token, cloud_id, issue_key)
        comments_task = self._fetch_all_comments(client, token, cloud_id, issue_key)
        changelog, comments = await asyncio.gather(changelog_task, comments_task)

        status_history = self._normalizer.parse_status_history(changelog)
        comment_bodies = [_adf_to_text(c.get("body")) for c in comments if c.get("body")]

        confluence_urls = extract_confluence_links(description, *comment_bodies)
        external_docs: list[dict[str, Any]] = []
        if confluence_urls:
            fetcher = ConfluenceFetcher(cloud_id=cloud_id, access_token=token)
            external_docs = await fetcher.fetch_pages(confluence_urls)

        entities = self._normalizer.normalize_issue(
            issue,
            site_url=site_url,
            project_key=project_key,
            cloud_id=cloud_id,
            status_history=status_history,
            sprint_field_id=sprint_field_id,
            comment_bodies=comment_bodies,
            external_docs=external_docs,
        )
        for comment in comments:
            entities.append(
                self._normalizer.normalize_comment(
                    comment,
                    issue_key=issue_key,
                    site_url=site_url,
                    project_key=project_key,
                    cloud_id=cloud_id,
                )
            )
        return entities

    async def _fetch_changelog(
        self,
        client: httpx.AsyncClient,
        token: str,
        cloud_id: str,
        issue_key: str,
    ) -> dict[str, Any]:
        url = f"https://api.atlassian.com/ex/jira/{cloud_id}/rest/api/3/issue/{issue_key}/changelog"
        start_at = 0
        max_results = 100
        all_values: list[dict[str, Any]] = []
        while True:
            resp = await _jira_request(
                client,
                "GET",
                url,
                headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
                params={"maxResults": max_results, "startAt": start_at},
            )
            if resp.status_code >= 300:
                break
            data = resp.json()
            batch = data.get("values") or []
            all_values.extend(batch)
            if len(batch) < max_results:
                break
            start_at += max_results
            if start_at > 1000:
                break
        return {"values": all_values}

    async def _fetch_all_comments(
        self,
        client: httpx.AsyncClient,
        token: str,
        cloud_id: str,
        issue_key: str,
    ) -> list[dict[str, Any]]:
        url = f"https://api.atlassian.com/ex/jira/{cloud_id}/rest/api/3/issue/{issue_key}/comment"
        start_at = 0
        max_results = 50
        all_comments: list[dict[str, Any]] = []
        while True:
            resp = await _jira_request(
                client,
                "GET",
                url,
                params={"startAt": start_at, "maxResults": max_results},
                headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            )
            if resp.status_code >= 300:
                break
            data = resp.json()
            batch = data.get("comments") or []
            all_comments.extend(batch)
            if len(batch) < max_results:
                break
            
            # Check if total is provided and we've fetched everything
            total = data.get("total")
            if total is not None and len(all_comments) >= total:
                break
                
            start_at += max_results
            if start_at > 2000:
                break
        return all_comments

    def _format_jql_cursor(self, cursor: str) -> str:
        """Convert a stored ISO8601 "updated" timestamp into the date/time
        literal format Jira's JQL parser actually accepts: "yyyy-MM-dd HH:mm".
        A full ISO8601 string (with seconds/milliseconds/offset, e.g.
        "2026-07-29T20:57:01.059+1000") is NOT a JQL date Jira recognizes —
        it's accepted syntactically (200 OK) but silently matches zero
        issues, which made incremental sync a permanent no-op instead of
        erroring loudly. A 1-minute buffer is subtracted so an issue updated
        exactly at the cursor boundary is never missed due to the loss of
        sub-minute precision.
        """
        normalized = cursor.replace("Z", "+00:00")
        try:
            parsed = datetime.fromisoformat(normalized)
        except ValueError:
            return cursor
        parsed -= timedelta(minutes=1)
        return parsed.strftime("%Y-%m-%d %H:%M")

    @property
    def normalizer(self) -> JiraNormalizer:
        return self._normalizer
