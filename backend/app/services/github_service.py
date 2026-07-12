from __future__ import annotations

import asyncio
import json
import secrets
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlencode
from uuid import UUID

import httpx

from app.config import settings
from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.core.logging import get_logger
from app.core.token_crypto import decrypt_secret, encrypt_secret
from app.db.models.oauth_connection import OAuthConnection
from app.infrastructure.redis_client import get_redis
from app.repositories.oauth_connection_repository import OAuthConnectionRepository

logger = get_logger(__name__)

GITHUB_AUTH_URL = "https://github.com/login/oauth/authorize"
GITHUB_TOKEN_URL = "https://github.com/login/oauth/access_token"
GITHUB_API = "https://api.github.com"
OAUTH_STATE_TTL_SEC = 600
GIT_COMMAND_TIMEOUT_SEC = 300


class GitHubService:
    def __init__(
        self,
        oauth_repo: OAuthConnectionRepository,
        project_repo: "ProjectRepository | None" = None,
    ) -> None:
        self._oauth = oauth_repo
        self._projects = project_repo

    def is_configured(self) -> bool:
        return bool(settings.github_client_id and settings.github_client_secret)

    async def create_authorize_url(self, user_id: UUID) -> str:
        if not self.is_configured():
            raise ValidationError("GitHub OAuth is not configured on this server")
        state = secrets.token_urlsafe(24)
        redis = get_redis()
        await redis.setex(
            f"github:oauth:state:{state}",
            OAUTH_STATE_TTL_SEC,
            json.dumps({"user_id": str(user_id)}),
        )
        params = {
            "client_id": settings.github_client_id,
            "redirect_uri": f"{settings.api_base_url}/api/v1/connectors/github/callback",
            "scope": settings.github_oauth_scopes,
            "state": state,
        }
        return f"{GITHUB_AUTH_URL}?{urlencode(params)}"

    async def consume_oauth_state(self, state: str) -> UUID:
        redis = get_redis()
        raw = await redis.get(f"github:oauth:state:{state}")
        if raw is None:
            raise ValidationError("OAuth state is invalid or expired")
        payload = json.loads(raw)
        return UUID(payload["user_id"])

    async def exchange_code(self, *, user_id: UUID, code: str, state: str) -> OAuthConnection:
        redis = get_redis()
        raw = await redis.getdel(f"github:oauth:state:{state}")
        if raw is None:
            raise ValidationError("OAuth state is invalid or expired")
        payload = json.loads(raw)
        if UUID(payload["user_id"]) != user_id:
            raise ValidationError("OAuth state does not match the current user")

        async with httpx.AsyncClient(timeout=30) as client:
            token_resp = await client.post(
                GITHUB_TOKEN_URL,
                headers={"Accept": "application/json"},
                json={
                    "client_id": settings.github_client_id,
                    "client_secret": settings.github_client_secret,
                    "code": code,
                    "redirect_uri": f"{settings.api_base_url}/api/v1/connectors/github/callback",
                },
            )
            if token_resp.status_code >= 300:
                raise ValidationError("GitHub token exchange failed")
            token_data = token_resp.json()
            access_token = token_data.get("access_token")
            if not access_token:
                raise ValidationError("GitHub did not return an access token")

            user_resp = await client.get(
                f"{GITHUB_API}/user",
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Accept": "application/vnd.github+json",
                },
            )
            if user_resp.status_code >= 300:
                raise ValidationError("Failed to load GitHub profile")
            profile = user_resp.json()

        expires_at = None
        if token_data.get("expires_in"):
            expires_at = datetime.now(UTC) + timedelta(seconds=int(token_data["expires_in"]))

        connection = OAuthConnection(
            user_id=user_id,
            provider="github",
            access_token_enc=encrypt_secret(access_token),
            refresh_token_enc=(
                encrypt_secret(token_data["refresh_token"])
                if token_data.get("refresh_token")
                else None
            ),
            scopes=token_data.get("scope") or settings.github_oauth_scopes,
            external_login=profile.get("login"),
            external_user_id=str(profile.get("id")) if profile.get("id") else None,
            token_expires_at=expires_at,
        )
        saved = await self._oauth.upsert_connection(connection)
        logger.info("github.connected", user_id=str(user_id), login=profile.get("login"))
        return saved

    async def disconnect(self, user_id: UUID) -> None:
        await self._oauth.deactivate(user_id, "github")

    async def get_connection(self, user_id: UUID) -> OAuthConnection | None:
        return await self._oauth.get_by_provider(user_id, "github")

    async def _access_token(self, user_id: UUID) -> str:
        conn = await self.get_connection(user_id)
        if conn is None:
            raise NotFoundError("GitHubConnection", str(user_id))
        return decrypt_secret(conn.access_token_enc)

    async def list_repos(self, user_id: UUID, *, page: int = 1, per_page: int = 50) -> list[dict]:
        token = await self._access_token(user_id)
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.get(
                f"{GITHUB_API}/user/repos",
                params={
                    "per_page": per_page,
                    "page": page,
                    "sort": "updated",
                    "direction": "desc",
                },
                headers={
                    "Authorization": f"Bearer {token}",
                    "Accept": "application/vnd.github+json",
                },
            )
            if resp.status_code >= 300:
                raise ValidationError("Failed to list GitHub repositories")
            rows = resp.json()
        return [
            {
                "id": row["id"],
                "full_name": row["full_name"],
                "name": row["name"],
                "owner": row["owner"]["login"],
                "private": row.get("private", False),
                "default_branch": row.get("default_branch") or "main",
                "html_url": row.get("html_url"),
                "clone_url": row.get("clone_url"),
                "updated_at": row.get("updated_at"),
            }
            for row in rows
        ]

    def clone_path(self, user_id: UUID, project_id: UUID) -> Path:
        return Path(settings.github_clone_root) / str(user_id) / str(project_id)

    async def _run_git(self, args: list[str]) -> subprocess.CompletedProcess[str]:
        return await asyncio.to_thread(
            subprocess.run,
            args,
            check=True,
            capture_output=True,
            text=True,
            timeout=GIT_COMMAND_TIMEOUT_SEC,
        )

    async def clone_or_pull(
        self,
        *,
        user_id: UUID,
        project_id: UUID,
        repo_full_name: str,
        branch: str,
    ) -> tuple[Path, str]:
        token = await self._access_token(user_id)
        dest = self.clone_path(user_id, project_id)
        dest.parent.mkdir(parents=True, exist_ok=True)
        clone_url = f"https://x-access-token:{token}@github.com/{repo_full_name}.git"

        if dest.exists() and (dest / ".git").exists():
            await self._run_git(["git", "-C", str(dest), "fetch", "origin", branch, "--depth", "1"])
            await self._run_git(["git", "-C", str(dest), "checkout", branch])
            await self._run_git(["git", "-C", str(dest), "reset", "--hard", f"origin/{branch}"])
        else:
            if dest.exists():
                import shutil

                shutil.rmtree(dest)
            await self._run_git(
                [
                    "git",
                    "clone",
                    "--depth",
                    "1",
                    "--branch",
                    branch,
                    clone_url,
                    str(dest),
                ]
            )

        head = await self._run_git(["git", "-C", str(dest), "rev-parse", "HEAD"])
        return dest, head.stdout.strip()

    async def ensure_unique_repo(self, user_id: UUID, repo_full_name: str) -> None:
        if self._projects is None:
            return
        existing = await self._projects.get_by_github_repo(user_id, repo_full_name)
        if existing is not None:
            raise ConflictError(f"Repository {repo_full_name} is already connected")
