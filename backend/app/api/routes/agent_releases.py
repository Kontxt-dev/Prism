from __future__ import annotations

import json
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from app.config import settings
from app.schemas.agent_release import AgentReleaseArtifact, AgentReleaseResponse

router = APIRouter(prefix="/agent", tags=["agent-releases"])


def _manifest_path() -> Path:
    return Path(settings.agent_releases_path) / "manifest.json"


def _releases_dir() -> Path:
    return Path(settings.agent_releases_path)


def _load_manifest() -> dict:
    path = _manifest_path()
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8-sig"))
    return {
        "version": settings.agent_version,
        "released_at": None,
        "notes": "Build agent installers with scripts/package-agent-release.ps1",
        "artifacts": [],
    }


def _artifact_url(platform: str) -> str:
    base = settings.api_base_url.rstrip("/")
    return f"{base}/api/v1/agent/releases/download/{platform}"


@router.get("/releases", response_model=AgentReleaseResponse)
async def list_agent_releases() -> AgentReleaseResponse:
    raw = _load_manifest()
    artifacts: list[AgentReleaseArtifact] = []
    for item in raw.get("artifacts") or []:
        platform = item.get("platform", "")
        filename = item.get("filename", "")
        file_path = _releases_dir() / filename
        available = file_path.is_file()
        artifacts.append(
            AgentReleaseArtifact(
                platform=platform,
                arch=item.get("arch"),
                filename=filename,
                size_bytes=item.get("size_bytes") if available else None,
                sha256=item.get("sha256") if available else None,
                download_url=_artifact_url(platform) if available else None,
                available=available,
            )
        )
    return AgentReleaseResponse(
        version=raw.get("version") or settings.agent_version,
        released_at=raw.get("released_at"),
        notes=raw.get("notes"),
        artifacts=artifacts,
    )


@router.get("/releases/download/{platform}")
async def download_agent_release(platform: str) -> FileResponse:
    raw = _load_manifest()
    match = next((a for a in (raw.get("artifacts") or []) if a.get("platform") == platform), None)
    if match is None:
        raise HTTPException(status_code=404, detail="Release not found for this platform")
    file_path = _releases_dir() / str(match.get("filename", ""))
    if not file_path.is_file():
        raise HTTPException(status_code=404, detail="Installer file not uploaded yet")
    return FileResponse(
        path=file_path,
        filename=file_path.name,
        media_type="application/octet-stream",
    )
