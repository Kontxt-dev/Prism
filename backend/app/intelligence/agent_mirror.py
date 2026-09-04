"""Materialize agent-uploaded files on the server for Zoekt lexical indexing.

GitHub projects are cloned under ``github_clone_root`` and picked up by the
Zoekt sidecar. Agent-only projects keep sources on the user's machine; this
module mirrors uploaded bytes to ``agent_mirror_root`` so Zoekt can index them
as ``prism-{project_id}``.
"""

from __future__ import annotations

import logging
import shutil
import subprocess
from pathlib import Path
from typing import Any

from app.config import settings
from app.intelligence.secret_gate import gate_file_for_index
from app.intelligence.zoekt_scope import (
    persist_zoekt_aliases_cache,
    write_zoekt_project_name,
)

logger = logging.getLogger(__name__)


def agent_mirror_path(user_id: str, project_id: str) -> Path:
    return Path(settings.agent_mirror_root) / str(user_id) / str(project_id)


def _safe_relative_path(path: str) -> str | None:
    normalized = path.replace("\\", "/").lstrip("/")
    if not normalized or normalized.startswith("..") or "/../" in f"/{normalized}/":
        return None
    parts = [p for p in normalized.split("/") if p and p != "."]
    if any(part == ".." for part in parts):
        return None
    return "/".join(parts)


def sync_agent_mirror_batch(
    *,
    user_id: str,
    project_id: str,
    file_sources: dict[str, str] | None = None,
    deleted_paths: list[str] | None = None,
    display_name: str | None = None,
) -> None:
    """Upsert/delete files in the server-side mirror (structural worker thread)."""
    root = agent_mirror_path(user_id, project_id)
    root.mkdir(parents=True, exist_ok=True)

    for raw_path in deleted_paths or []:
        rel = _safe_relative_path(raw_path)
        if not rel:
            continue
        target = root / rel
        if target.is_file():
            target.unlink(missing_ok=True)
        elif target.is_dir():
            shutil.rmtree(target, ignore_errors=True)

    written = 0
    for raw_path, content in (file_sources or {}).items():
        rel = _safe_relative_path(raw_path)
        if not rel:
            continue
        action, gated_content, reason = gate_file_for_index(rel, content or "")
        if action == "deny":
            logger.info(
                "agent_mirror.secret_gate.denied",
                extra={"path": rel, "reason": reason, "project_id": project_id},
            )
            continue
        body = gated_content if action == "redact" else content
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body or "", encoding="utf-8")
        written += 1

    if written or deleted_paths:
        logger.info(
            "agent_mirror.batch_synced",
            extra={
                "project_id": project_id,
                "written": written,
                "deleted": len(deleted_paths or []),
            },
        )

    if display_name:
        name_file = root / ".prism" / "display-name"
        name_file.parent.mkdir(parents=True, exist_ok=True)
        name_file.write_text(display_name.strip() + "\n", encoding="utf-8")


def finalize_agent_mirror(
    *,
    user_id: str,
    project_id: str,
    display_name: str | None = None,
) -> None:
    """Prepare mirror for Zoekt: metadata, minimal git repo, aliases cache."""
    root = agent_mirror_path(user_id, project_id)
    if not root.is_dir() or not any(root.iterdir()):
        logger.info(
            "agent_mirror.finalize_skipped_empty",
            extra={"project_id": project_id},
        )
        return

    write_zoekt_project_name(root, project_id)
    persist_zoekt_aliases_cache(project_id, root)

    git_dir = root / ".git"
    if not git_dir.exists():
        subprocess.run(
            ["git", "init"],
            cwd=root,
            check=False,
            capture_output=True,
            text=True,
        )
        # Zoekt sidecar discovers repos via ``find …/.git``; empty commit optional.
        subprocess.run(
            ["git", "config", "user.email", "prism@local"],
            cwd=root,
            check=False,
            capture_output=True,
        )
        subprocess.run(
            ["git", "config", "user.name", "Prism Agent Mirror"],
            cwd=root,
            check=False,
            capture_output=True,
        )

    if display_name:
        name_file = root / ".prism" / "display-name"
        name_file.parent.mkdir(parents=True, exist_ok=True)
        name_file.write_text(display_name.strip() + "\n", encoding="utf-8")

    logger.info(
        "agent_mirror.finalized",
        extra={"project_id": project_id, "path": str(root)},
    )


def delete_agent_mirror(user_id: str, project_id: str) -> None:
    root = agent_mirror_path(user_id, project_id)
    if root.is_dir():
        shutil.rmtree(root, ignore_errors=True)
        logger.info(
            "agent_mirror.deleted",
            extra={"project_id": project_id, "path": str(root)},
        )


def should_mirror_agent_batch(project: Any, *, used_server_root_scan: bool) -> bool:
    """Mirror when content came from agent upload, not a server-side clone scan."""
    if used_server_root_scan:
        return False
    if getattr(project, "is_overlay", False):
        return False
    from app.core.enums import ProjectSource

    if getattr(project, "source", None) != ProjectSource.AGENT.value:
        return False
    return True
