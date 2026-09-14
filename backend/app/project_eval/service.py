"""Project eval application service: create/get/cancel/publish/triage/handoff."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.access import get_membership_role, load_project_for_user
from app.core.enums import IndexStatus
from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.core.roles import role_gte
from app.db.models.chat_conversation import ChatConversation
from app.db.models.chat_message import ChatMessage
from app.db.models.organization import AuditEvent
from app.db.models.project import Project
from app.db.models.project_eval import ProjectEvalFinding, ProjectEvalRun, ProjectEvalTriage
from app.db.models.user import User
from app.project_eval.coordinator import (
    active_key,
    cancel_key,
    entire_lock_key,
    eval_settings_hash,
)
from app.project_eval.merge import cache_key_matches, eval_cache_eligible
from app.project_eval.queue import enqueue_run
from app.project_eval.writer import chat_seed, enhance_draft, enhance_multi
from app.repositories.chat_repository import ChatConversationRepository, ChatMessageRepository
from app.repositories.project_overlays_repository import ProjectOverlaysRepository

SEVERITY_RANK = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}


def _run_payload(run: ProjectEvalRun) -> dict[str, Any]:
    return {
        "id": str(run.id),
        "project_id": str(run.project_id),
        "overlay_project_id": str(run.overlay_project_id) if run.overlay_project_id else None,
        "scope": run.scope,
        "status": run.status,
        "base_ref": run.base_ref,
        "head_ref": run.head_ref,
        "changed_paths": run.changed_paths or [],
        "shapes": run.shapes or [],
        "progress": run.progress or {},
        "summary": run.summary or {},
        "published_at": run.published_at.isoformat() if run.published_at else None,
        "error_text": run.error_text,
        "index_generation": run.index_generation,
        "overlay_merkle": run.overlay_merkle,
        "created_by": str(run.created_by),
        "created_at": run.created_at.isoformat() if run.created_at else None,
        "updated_at": run.updated_at.isoformat() if run.updated_at else None,
    }


def _finding_payload(row: ProjectEvalFinding) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "run_id": str(row.run_id),
        "fingerprint": row.fingerprint,
        "area": row.area,
        "stage": row.stage,
        "shape": row.shape,
        "severity": row.severity,
        "verdict": row.verdict,
        "candidate_kind": row.candidate_kind,
        "title": row.title,
        "body": row.body,
        "evidence": row.evidence or [],
        "how_to_verify": row.how_to_verify,
        "live_source": row.live_source,
        "regression": row.regression,
        "triage_status": row.triage_status,
        "signal": row.signal,
        "chat_conversation_id": str(row.chat_conversation_id) if row.chat_conversation_id else None,
        "enhance_conversation_id": str(row.enhance_conversation_id)
        if row.enhance_conversation_id
        else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


async def project_role(session: AsyncSession, user: User, project: Project) -> str:
    if project.user_id == user.id:
        return "owner"
    if project.organization_id:
        role = await get_membership_role(user.id, project.organization_id, session)
        if role:
            return role
    return "viewer"


async def _audit(
    session: AsyncSession,
    *,
    user: User,
    action: str,
    resource_id: str,
    details: dict[str, Any] | None = None,
) -> None:
    session.add(
        AuditEvent(
            actor_user_id=user.id,
            tenant_id=None,
            action=action,
            resource_type="project_eval",
            resource_id=resource_id,
            details=details,
        )
    )


class ProjectEvalService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _lock_or_conflict(self, user_id: UUID, project_id: UUID, scope: str) -> None:
        from app.infrastructure.redis_client import get_redis

        redis = get_redis()
        ttl = 1860 if scope == "entire_project" else 660
        ok = await redis.set(active_key(user_id, project_id, scope), "1", nx=True, ex=ttl)
        if not ok:
            raise ConflictError("An eval run is already active for this scope")
        if scope == "entire_project":
            locked = await redis.set(entire_lock_key(project_id), "1", nx=True, ex=ttl)
            if not locked:
                await redis.delete(active_key(user_id, project_id, scope))
                raise ConflictError("An entire-project eval is already running")

    async def create_run(
        self,
        user: User,
        project_id: UUID,
        *,
        scope: str,
        base_ref: str | None = None,
        head_ref: str | None = None,
        path_prefixes: list[str] | None = None,
        force: bool = False,
    ) -> tuple[ProjectEvalRun, bool]:
        project = await load_project_for_user(self._session, user.id, project_id, min_role="viewer")
        role = await project_role(self._session, user, project)
        if scope == "entire_project" and not role_gte(role, "admin"):
            raise ForbiddenError("Entire project eval requires owner or admin")
        if scope == "my_changes" and not role_gte(role, "member"):
            raise ForbiddenError("My changes eval requires member role")
        if scope not in {"my_changes", "entire_project"}:
            raise ValidationError("scope must be my_changes or entire_project")

        overlay_id = None
        merkle = None
        overlays = ProjectOverlaysRepository(self._session)
        overlay = await overlays.get_for_user(user.id, project.id)
        if scope == "my_changes" and overlay is not None and overlay.status not in {
            "idle",
            "failed",
            None,
        }:
            ov_project = await self._session.get(Project, overlay.overlay_project_id)
            if ov_project is None or ov_project.index_status != IndexStatus.READY_SEMANTIC.value:
                raise ConflictError("overlay_index_status: Overlay index is not ready")
            overlay_id = overlay.overlay_project_id
            merkle = overlay.last_merkle

        if project.index_status != IndexStatus.READY_SEMANTIC.value:
            raise ConflictError("Project index is not ready_semantic")

        if scope == "my_changes" and overlay_id is None:
            from app.context.live_fs import is_live_available

            live = await is_live_available(project, user_id=user.id, session=self._session)
            if not live and not project.github_repo_full_name:
                raise ConflictError("Eval needs a desktop agent, an overlay, or a GitHub branch")
            if not live and project.github_repo_full_name and not (head_ref or "").strip():
                raise ValidationError("Connect the desktop agent or pass a branch")

        settings_hash = eval_settings_hash()
        if not force and eval_cache_eligible(scope=scope, overlay_id=overlay_id):
            cached = await self._cached_run(
                user.id,
                project.id,
                scope,
                overlay_id,
                project.index_generation,
                merkle,
                settings_hash,
                base_ref=base_ref,
                path_prefixes=path_prefixes,
            )
            if cached is not None:
                summary = dict(cached.summary or {})
                summary["cached"] = True
                cached.summary = summary
                await self._session.flush()
                return cached, True

        await self._lock_or_conflict(user.id, project.id, scope)
        run = ProjectEvalRun(
            org_id=project.organization_id,
            project_id=project.id,
            overlay_project_id=overlay_id,
            created_by=user.id,
            scope=scope,
            status="queued",
            index_generation=project.index_generation,
            overlay_merkle=merkle,
            base_ref=base_ref,
            head_ref=head_ref,
            path_prefixes=path_prefixes,
            correlation_id=None,
            summary={"settings_hash": settings_hash, "cached": False},
        )
        self._session.add(run)
        run.correlation_id = str(run.id)
        await self._session.commit()
        await self._session.refresh(run)
        await enqueue_run(run.id)
        return run, False

    async def _cached_run(
        self,
        user_id: UUID,
        project_id: UUID,
        scope: str,
        overlay_id: UUID | None,
        index_generation: int,
        merkle: str | None,
        settings_hash: str,
        *,
        base_ref: str | None = None,
        path_prefixes: list[str] | None = None,
    ) -> ProjectEvalRun | None:
        stmt = (
            select(ProjectEvalRun)
            .where(
                ProjectEvalRun.created_by == user_id,
                ProjectEvalRun.project_id == project_id,
                ProjectEvalRun.scope == scope,
                ProjectEvalRun.status == "completed",
            )
            .order_by(ProjectEvalRun.created_at.desc())
            .limit(5)
        )
        rows = list((await self._session.execute(stmt)).scalars().all())
        for row in rows:
            if cache_key_matches(
                index_generation=index_generation,
                overlay_merkle=merkle,
                changed_paths=None,
                settings_hash=settings_hash,
                base_ref=base_ref,
                path_prefixes=path_prefixes,
                other={
                    "index_generation": row.index_generation,
                    "overlay_merkle": row.overlay_merkle,
                    "changed_paths": row.changed_paths,
                    "base_ref": row.base_ref,
                    "path_prefixes": row.path_prefixes,
                    "summary": row.summary,
                },
            ):
                if (row.overlay_project_id or None) != (overlay_id or None):
                    continue
                return row
        return None

    async def get_latest_run(
        self, user: User, project_id: UUID, scope: str = "my_changes"
    ) -> ProjectEvalRun | None:
        project = await load_project_for_user(self._session, user.id, project_id, min_role="viewer")
        stmt = (
            select(ProjectEvalRun)
            .where(
                ProjectEvalRun.project_id == project.id,
                ProjectEvalRun.scope == scope,
            )
        )
        if scope == "my_changes":
            stmt = stmt.where(ProjectEvalRun.created_by == user.id)
        stmt = stmt.order_by(ProjectEvalRun.created_at.desc()).limit(1)
        run = (await self._session.execute(stmt)).scalar_one_or_none()
        return run

    async def get_run(self, user: User, project_id: UUID, run_id: UUID) -> ProjectEvalRun:
        project = await load_project_for_user(self._session, user.id, project_id, min_role="viewer")
        run = await self._session.get(ProjectEvalRun, run_id)
        if run is None or run.project_id != project.id:
            raise NotFoundError("EvalRun", str(run_id))
        role = await project_role(self._session, user, project)
        if run.overlay_project_id is not None and run.created_by != user.id:
            raise NotFoundError("EvalRun", str(run_id))
        if not role_gte(role, "member") and run.published_at is None:
            raise ForbiddenError("Viewers can only read the published team report")
        return run

    async def cancel(self, user: User, project_id: UUID, run_id: UUID) -> ProjectEvalRun:
        run = await self.get_run(user, project_id, run_id)
        project = await load_project_for_user(self._session, user.id, project_id, min_role="member")
        role = await project_role(self._session, user, project)
        if run.created_by != user.id and not role_gte(role, "admin"):
            raise ForbiddenError("Only the creator or an admin can cancel")
        from app.infrastructure.redis_client import get_redis

        await get_redis().set(cancel_key(run.id), "1", ex=3600)
        if run.status not in {"completed", "failed", "cancelled"}:
            run.status = "cancelled"
        await _audit(self._session, user=user, action="eval.cancel", resource_id=str(run.id))
        return run

    async def list_findings(
        self,
        user: User,
        project_id: UUID,
        run_id: UUID,
        *,
        limit: int = 50,
        cursor: str | None = None,
        area: str | None = None,
        severity: str | None = None,
        path_prefix: str | None = None,
        verdict: str | None = None,
        this_diff: bool = False,
        work_key: str | None = None,
        live_source: str | None = None,
    ) -> dict[str, Any]:
        run = await self.get_run(user, project_id, run_id)
        limit = min(max(limit, 1), 200)
        stmt = select(ProjectEvalFinding).where(ProjectEvalFinding.run_id == run.id)
        if area:
            stmt = stmt.where(ProjectEvalFinding.area == area)
        if severity:
            stmt = stmt.where(ProjectEvalFinding.severity == severity)
        if verdict:
            stmt = stmt.where(ProjectEvalFinding.verdict == verdict)
        if live_source:
            stmt = stmt.where(ProjectEvalFinding.live_source == live_source)
        rows = list((await self._session.execute(stmt)).scalars().all())
        changed = set(run.changed_paths or [])

        def _ok(row: ProjectEvalFinding) -> bool:
            if this_diff and changed:
                paths = [str(e.get("path")) for e in (row.evidence or []) if isinstance(e, dict)]
                if not any(p in changed for p in paths):
                    return False
            if path_prefix:
                paths = [str(e.get("path")) for e in (row.evidence or []) if isinstance(e, dict)]
                if not any(p.startswith(path_prefix) for p in paths):
                    return False
            if work_key:
                pins = ""
                return work_key in (row.body or "") or work_key in pins
            return True

        filtered = [r for r in rows if _ok(r)]
        filtered.sort(
            key=lambda r: (SEVERITY_RANK.get(r.severity, 9), str(r.id))
        )
        start = 0
        if cursor:
            for i, row in enumerate(filtered):
                token = f"{SEVERITY_RANK.get(row.severity, 9)}:{row.id}"
                if token == cursor:
                    start = i + 1
                    break
        page = filtered[start : start + limit]
        next_cursor = None
        if start + limit < len(filtered) and page:
            last = page[-1]
            next_cursor = f"{SEVERITY_RANK.get(last.severity, 9)}:{last.id}"
        return {
            "items": [_finding_payload(r) for r in page],
            "next_cursor": next_cursor,
        }

    async def team_report(self, user: User, project_id: UUID) -> dict[str, Any]:
        project = await load_project_for_user(self._session, user.id, project_id, min_role="viewer")
        run = (
            await self._session.execute(
                select(ProjectEvalRun)
                .where(
                    ProjectEvalRun.project_id == project.id,
                    ProjectEvalRun.published_at.is_not(None),
                    ProjectEvalRun.scope == "entire_project",
                )
                .order_by(ProjectEvalRun.published_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if run is None:
            raise NotFoundError("TeamReport", str(project_id))
        findings = (
            await self._session.execute(
                select(ProjectEvalFinding).where(ProjectEvalFinding.run_id == run.id)
            )
        ).scalars().all()
        return {
            "run": _run_payload(run),
            "findings": [_finding_payload(r) for r in findings],
        }

    async def publish(self, user: User, project_id: UUID, run_id: UUID) -> ProjectEvalRun:
        project = await load_project_for_user(self._session, user.id, project_id, min_role="admin")
        role = await project_role(self._session, user, project)
        if not role_gte(role, "admin"):
            raise ForbiddenError("Publishing requires owner or admin")
        run = await self._session.get(ProjectEvalRun, run_id)
        if run is None or run.project_id != project.id:
            raise NotFoundError("EvalRun", str(run_id))
        if run.scope != "entire_project" or run.status != "completed":
            raise ValidationError("Only a completed entire-project run can be published")
        prev = (
            await self._session.execute(
                select(ProjectEvalRun).where(
                    ProjectEvalRun.project_id == project.id,
                    ProjectEvalRun.published_at.is_not(None),
                    ProjectEvalRun.id != run.id,
                )
            )
        ).scalars().all()
        for row in prev:
            row.published_at = None
        run.published_at = datetime.now(UTC)
        await _audit(
            self._session,
            user=user,
            action="eval.publish",
            resource_id=str(run.id),
            details={"project_id": str(project.id)},
        )
        return run

    async def triage(
        self,
        user: User,
        project_id: UUID,
        finding_id: UUID,
        *,
        status: str,
        note: str | None,
    ) -> ProjectEvalFinding:
        finding = await self._session.get(ProjectEvalFinding, finding_id)
        if finding is None:
            raise NotFoundError("EvalFinding", str(finding_id))
        run = await self.get_run(user, project_id, finding.run_id)
        project = await load_project_for_user(self._session, user.id, project_id, min_role="member")
        role = await project_role(self._session, user, project)
        if run.scope == "my_changes" and run.created_by != user.id:
            raise ForbiddenError("Only the run creator can triage my-changes findings")
        if run.published_at is not None and not role_gte(role, "admin"):
            raise ForbiddenError("Admin required to triage the team report")
        finding.triage_status = status
        existing = await self._session.get(
            ProjectEvalTriage, (project.id, finding.fingerprint)
        )
        if existing is None:
            self._session.add(
                ProjectEvalTriage(
                    project_id=project.id,
                    fingerprint=finding.fingerprint,
                    status=status,
                    note=note,
                    actor_user_id=user.id,
                )
            )
        else:
            existing.status = status
            existing.note = note
            existing.actor_user_id = user.id
        await _audit(
            self._session,
            user=user,
            action="eval.triage",
            resource_id=str(finding.id),
            details={"status": status},
        )
        return finding

    async def handoff_chat(
        self, user: User, project_id: UUID, finding_id: UUID
    ) -> dict[str, str]:
        finding = await self._finding_for_handoff(user, project_id, finding_id)
        if finding.chat_conversation_id:
            return {"conversation_id": str(finding.chat_conversation_id), "mode": "chat"}
        convs = ChatConversationRepository(self._session)
        msgs = ChatMessageRepository(self._session)
        conversation = await convs.add(
            ChatConversation(user_id=user.id, project_id=project_id, mode="chat")
        )
        draft = _row_to_draft(finding)
        seed = chat_seed(draft, str(finding.id))
        try:
            from app.project_eval.llm import LlmBudget
            from app.project_eval.writer import polish_once

            polished = await polish_once(
                seed,
                budget=LlmBudget(remaining=1),
                user_id=str(user.id),
                project_id=str(project_id),
                correlation_id=str(finding.id),
            )
            if polished:
                seed = polished
        except Exception:
            pass
        await msgs.add(
            ChatMessage(
                conversation_id=conversation.id,
                role="user",
                content=seed,
            )
        )
        conversation.pinned_work_keys = {"eval_finding_id": str(finding.id), "pins": []}
        conversation.title = finding.title[:200]
        finding.chat_conversation_id = conversation.id
        await self._session.flush()
        return {"conversation_id": str(conversation.id), "mode": "chat"}

    async def handoff_enhance(
        self,
        user: User,
        project_id: UUID,
        finding_id: UUID,
        extra_ids: list[UUID] | None = None,
    ) -> dict[str, str]:
        primary = await self._finding_for_handoff(user, project_id, finding_id)
        ids = [finding_id] + [i for i in (extra_ids or []) if i != finding_id]
        findings = [primary]
        for fid in ids[1:]:
            findings.append(await self._finding_for_handoff(user, project_id, fid))
        if len(findings) == 1 and primary.enhance_conversation_id:
            return {
                "conversation_id": str(primary.enhance_conversation_id),
                "mode": "enhance",
            }
        convs = ChatConversationRepository(self._session)
        msgs = ChatMessageRepository(self._session)
        conversation = await convs.add(
            ChatConversation(user_id=user.id, project_id=project_id, mode="enhance")
        )
        drafts = [_row_to_draft(f) for f in findings]
        text = enhance_draft(drafts[0]) if len(drafts) == 1 else enhance_multi(drafts)
        await msgs.add(
            ChatMessage(conversation_id=conversation.id, role="user", content=text)
        )
        conversation.title = (
            findings[0].title[:200] if len(findings) == 1 else f"{len(findings)} findings"
        )
        for row in findings:
            row.enhance_conversation_id = conversation.id
        await self._session.flush()
        return {"conversation_id": str(conversation.id), "mode": "enhance"}

    async def _finding_for_handoff(
        self, user: User, project_id: UUID, finding_id: UUID
    ) -> ProjectEvalFinding:
        finding = await self._session.get(ProjectEvalFinding, finding_id)
        if finding is None:
            raise NotFoundError("EvalFinding", str(finding_id))
        await self.get_run(user, project_id, finding.run_id)
        project = await load_project_for_user(self._session, user.id, project_id, min_role="member")
        role = await project_role(self._session, user, project)
        if not role_gte(role, "member"):
            raise ForbiddenError("Ask in Chat / Fix in Enhance requires member")
        return finding


def _row_to_draft(row: ProjectEvalFinding):
    from app.project_eval.schemas import FindingDraft

    return FindingDraft(
        title=row.title,
        body=row.body,
        severity=row.severity,  # type: ignore[arg-type]
        area=row.area,  # type: ignore[arg-type]
        verdict=row.verdict,  # type: ignore[arg-type]
        candidate_kind=row.candidate_kind,
        evidence=row.evidence or [],
        how_to_verify=row.how_to_verify,
        stage=row.stage,
        fingerprint=row.fingerprint,
        signal=row.signal,  # type: ignore[arg-type]
    )
