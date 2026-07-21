from __future__ import annotations

import hashlib
import hmac
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.logging import get_logger
from app.repositories.project_repository import ProjectRepository
from app.tasks.github_tasks import schedule_github_index

logger = get_logger(__name__)


class GitHubWebhookHandler:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._projects = ProjectRepository(session)

    def verify_signature(self, raw_body: bytes, *, signature: str | None) -> bool:
        secret = settings.github_webhook_secret
        if not secret:
            # Misconfigured webhooks should fail closed in production-like setups.
            return False
        if not signature:
            return False
        digest = hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
        expected = f"sha256={digest}"
        return hmac.compare_digest(expected, signature.strip())

    async def handle_event(self, event: str | None, payload: dict[str, Any]) -> dict[str, Any]:
        if event != "push":
            return {"status": "ignored", "reason": f"unsupported event {event}"}

        repo = (payload.get("repository") or {}).get("full_name")
        after = payload.get("after")
        deleted = bool(payload.get("deleted"))
        ref = payload.get("ref") or ""
        if not repo or deleted or not after or after == "0" * 40:
            return {"status": "ignored", "reason": "no usable push tip"}

        branch = ref.removeprefix("refs/heads/") if ref.startswith("refs/heads/") else None
        projects = await self._projects.list_by_github_repo(repo)
        if not projects:
            return {"status": "ignored", "reason": "no matching projects"}

        enqueued = 0
        skipped = 0
        for project in projects:
            default_branch = project.github_default_branch or "main"
            if branch and branch != default_branch:
                skipped += 1
                continue
            if project.remote_head_sha and project.remote_head_sha == after:
                skipped += 1
                logger.info(
                    "github.webhook.unchanged",
                    project_id=str(project.id),
                    sha=after,
                )
                continue
            await schedule_github_index(
                project.id,
                project.user_id,
                repo,
                default_branch,
                force=False,
                target_sha=after,
            )
            enqueued += 1

        return {
            "status": "accepted",
            "enqueued": enqueued,
            "skipped": skipped,
            "repo": repo,
            "sha": after,
        }
