from __future__ import annotations

import json
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from app.config import settings
from app.schemas.extension_release import ExtensionReleaseArtifact, ExtensionReleaseResponse

router = APIRouter(prefix="/extension", tags=["extension-releases"])


def _manifest_path() -> Path:
    return Path(settings.extension_releases_path) / "manifest.json"


def _releases_dir() -> Path:
    return Path(settings.extension_releases_path)


def _load_manifest() -> dict:
    path = _manifest_path()
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8-sig"))
    return {
        "version": "0.1.0",
        "released_at": None,
        "notes": "Build extension zips with scripts/package-extensions.ps1",
        "artifacts": [],
    }


def _artifact_url(provider: str) -> str:
    base = settings.api_base_url.rstrip("/")
    return f"{base}/api/v1/extension/releases/download/{provider}"


def _store_url(provider: str) -> str | None:
    if provider == "chatgpt":
        return settings.chatgpt_extension_store_url or None
    if provider == "claude":
        return settings.claude_extension_store_url or None
    return None


@router.get("/releases", response_model=ExtensionReleaseResponse)
async def list_extension_releases() -> ExtensionReleaseResponse:
    raw = _load_manifest()
    artifacts: list[ExtensionReleaseArtifact] = []
    for item in raw.get("artifacts") or []:
        provider = str(item.get("provider") or "")
        filename = str(item.get("filename") or "")
        file_path = _releases_dir() / filename
        available = file_path.is_file()
        artifacts.append(
            ExtensionReleaseArtifact(
                provider=provider,
                filename=filename,
                size_bytes=item.get("size_bytes") if available else None,
                sha256=item.get("sha256") if available else None,
                download_url=_artifact_url(provider) if available else None,
                available=available,
                chrome_web_store_url=_store_url(provider),
            )
        )
    return ExtensionReleaseResponse(
        version=raw.get("version") or "0.1.0",
        released_at=raw.get("released_at"),
        notes=raw.get("notes"),
        api_base=raw.get("api_base") or settings.api_base_url,
        artifacts=artifacts,
    )


@router.get("/releases/download/{provider}")
async def download_extension_release(provider: str) -> FileResponse:
    raw = _load_manifest()
    match = next(
        (a for a in (raw.get("artifacts") or []) if a.get("provider") == provider),
        None,
    )
    if match is None:
        raise HTTPException(status_code=404, detail="Release not found for this provider")
    file_path = _releases_dir() / str(match.get("filename", ""))
    if not file_path.is_file():
        raise HTTPException(status_code=404, detail="Extension zip not uploaded yet")
    return FileResponse(
        path=file_path,
        filename=file_path.name,
        media_type="application/zip",
    )
