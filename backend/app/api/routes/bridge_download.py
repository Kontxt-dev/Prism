"""Bridge binary download and bootstrap helpers."""
from __future__ import annotations

import os
import platform
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse, PlainTextResponse

from app.config import settings

bridge_assets_router = APIRouter(prefix="/connections/bridge", tags=["bridge"])

_PLATFORM_FILES: dict[str, str] = {
    "darwin-arm64": "prism-bridge-darwin-arm64",
    "darwin-amd64": "prism-bridge-darwin-amd64",
    "linux-amd64": "prism-bridge-linux-amd64",
    "windows-amd64": "prism-bridge-windows-amd64.exe",
}


def _bridge_dist_dir() -> Path:
    if override := os.environ.get("BRIDGE_DIST_PATH"):
        return Path(override)
    here = Path(__file__).resolve()
    repo_dist = here.parents[4] / "bridge" / "dist"
    if repo_dist.is_dir():
        return repo_dist
    return here.parents[3] / "bridge" / "dist"

_PLATFORM_FILES: dict[str, str] = {
    "darwin-arm64": "prism-bridge-darwin-arm64",
    "darwin-amd64": "prism-bridge-darwin-amd64",
    "linux-amd64": "prism-bridge-linux-amd64",
    "windows-amd64": "prism-bridge-windows-amd64.exe",
}


def _detect_platform(user_agent: str, explicit: str | None) -> str:
    if explicit and explicit in _PLATFORM_FILES:
        return explicit

    ua = user_agent.lower()
    system = platform.system().lower()
    machine = platform.machine().lower()

    if "mac" in ua or system == "darwin":
        if "arm" in machine or machine == "aarch64":
            return "darwin-arm64"
        return "darwin-amd64"
    if "win" in ua or system == "windows":
        return "windows-amd64"
    return "linux-amd64"


@bridge_assets_router.get("/releases")
async def list_bridge_releases() -> dict:
    """Available Bridge binaries and whether each is on disk."""
    api = settings.api_base_url.rstrip("/")
    items = []
    for plat, filename in _PLATFORM_FILES.items():
        path = _bridge_dist_dir() / filename
        items.append({
            "platform": plat,
            "filename": filename,
            "available": path.is_file(),
            "download_url": f"{api}/api/v1/connections/bridge/download?platform={plat}",
        })
    return {"releases": items}


@bridge_assets_router.get("/download")
async def download_bridge(
    request: Request,
    platform_key: str | None = Query(None, alias="platform"),
) -> FileResponse:
    """Download the Bridge binary for the user's OS (or explicit platform)."""
    plat = _detect_platform(request.headers.get("user-agent", ""), platform_key)
    filename = _PLATFORM_FILES.get(plat)
    if not filename:
        raise HTTPException(status_code=400, detail=f"Unknown platform: {plat}")

    path = _bridge_dist_dir() / filename
    if not path.is_file():
        raise HTTPException(
            status_code=503,
            detail=(
                f"Bridge binary not built for {plat}. "
                "Run: cd bridge && make build-all"
            ),
        )

    return FileResponse(
        path,
        media_type="application/octet-stream",
        filename="prism-bridge" if not filename.endswith(".exe") else "prism-bridge.exe",
    )


@bridge_assets_router.get("/bootstrap.sh")
async def bootstrap_shell_script(
    code: str = Query(..., min_length=9, max_length=9),
    api: str = Query(..., alias="api"),
) -> PlainTextResponse:
    """One-shot install script: download Bridge, install, pair, start daemon."""
    api_base = api.rstrip("/")
    script = f"""#!/usr/bin/env bash
set -euo pipefail

PRISM_API="{api_base}"
PAIR_CODE="{code.upper()}"

echo "→ Installing Prism Bridge..."

OS="$(uname -s | tr '[:upper:]' '[:lower:]')"
ARCH="$(uname -m)"
case "$OS-$ARCH" in
  darwin-arm64|darwin-aarch64) PLATFORM="darwin-arm64" ;;
  darwin-x86_64)             PLATFORM="darwin-amd64" ;;
  linux-x86_64|linux-amd64)  PLATFORM="linux-amd64" ;;
  *) echo "Unsupported OS/arch: $OS $ARCH"; exit 1 ;;
esac

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

curl -fsSL "$PRISM_API/api/v1/connections/bridge/download?platform=$PLATFORM" -o "$TMP/prism-bridge"
chmod +x "$TMP/prism-bridge"

"$TMP/prism-bridge" install
export PATH="$HOME/.prism/bin:$PATH"

"$HOME/.prism/bin/prism-bridge" open --code "$PAIR_CODE" --api-url "$PRISM_API"

echo ""
echo "✓ Prism Bridge is connected. Restart Cursor once if tools do not appear."
"""
    return PlainTextResponse(
        script,
        media_type="text/x-shellscript",
        headers={"Content-Disposition": 'attachment; filename="install-prism-bridge.sh"'},
    )


@bridge_assets_router.get("/bootstrap.command")
async def bootstrap_macos_command(
    code: str = Query(..., min_length=9, max_length=9),
    api: str = Query(..., alias="api"),
) -> PlainTextResponse:
    """macOS double-clickable installer (.command)."""
    api_base = api.rstrip("/")
    script = f"""#!/bin/bash
cd "$(dirname "$0")"
curl -fsSL "{api_base}/api/v1/connections/bridge/bootstrap.sh?code={code.upper()}&api={api_base}" | bash
read -p "Press Enter to close..."
"""
    return PlainTextResponse(
        script,
        media_type="text/x-shellscript",
        headers={"Content-Disposition": 'attachment; filename="Install-Prism-Bridge.command"'},
    )
