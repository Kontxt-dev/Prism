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


def _bootstrap_sh_body(api_base: str, code: str) -> str:
    return f"""#!/usr/bin/env bash
set -euo pipefail

PRISM_API="{api_base}"
PAIR_CODE="{code.upper()}"

echo ""
echo "→ Installing Prism Bridge..."
echo ""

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

PRISM_BIN="$HOME/.prism/bin/prism-bridge"
"$PRISM_BIN" open --code "$PAIR_CODE" --api-url "$PRISM_API"
"$PRISM_BIN" install-hooks

echo ""
echo "✓ Prism Bridge is connected."
read -r -p "Enter your project folder path to sync (or press Enter to skip): " PROJECT_PATH
if [ -n "$PROJECT_PATH" ]; then
  "$PRISM_BIN" sync-workspace --path "$PROJECT_PATH"
fi
echo "  Restart Cursor once if Prism tools do not appear under MCP."
echo ""
"$PRISM_BIN" manage &
read -r -p "Press Enter to close..."
"""


def _bootstrap_bat_body(api_base: str, code: str) -> str:
    return f"""@echo off
setlocal EnableExtensions
title Prism Bridge Installer

set "PRISM_API={api_base}"
set "PAIR_CODE={code.upper()}"

echo.
echo  Installing Prism Bridge...
echo.

set "TMP_DIR=%TEMP%\\prism-install-%RANDOM%"
mkdir "%TMP_DIR%" 2>nul
set "DL=%TMP_DIR%\\prism-bridge.exe"

curl -fsSL "%PRISM_API%/api/v1/connections/bridge/download?platform=windows-amd64" -o "%DL%"
if errorlevel 1 (
  echo [ERROR] Download failed. Check your internet connection.
  pause
  exit /b 1
)

"%DL%" install
if errorlevel 1 (
  echo [ERROR] Install failed.
  pause
  exit /b 1
)

set "PRISM_BIN=%USERPROFILE%\\.prism\\bin\\prism-bridge.exe"

"%PRISM_BIN%" open --code %PAIR_CODE% --api-url %PRISM_API%
if errorlevel 1 (
  echo [ERROR] Pairing failed. Return to the Prism web app and click Connect again.
  pause
  exit /b 1
)

"%PRISM_BIN%" install-hooks

rmdir /s /q "%TMP_DIR%" 2>nul

echo.
echo  Prism Bridge is connected.
echo  Select your Cursor project folder to sync with Prism...
echo.

for %%I in ("%PRISM_BIN%") do set "PICK_PS1=%%~dpIpick-workspace.ps1"
if exist "%PICK_PS1%" (
  powershell.exe -NoProfile -ExecutionPolicy Bypass -STA -File "%PICK_PS1%"
) else (
  "%PRISM_BIN%" pick-workspace
)

echo.
echo  Opening Bridge Manager — use Disconnect there when you want to stop.
echo.

for %%I in ("%PRISM_BIN%") do set "MANAGER_PS1=%%~dpIprism-manager.ps1"
if exist "%MANAGER_PS1%" (
  start "" powershell.exe -NoProfile -ExecutionPolicy Bypass -STA -File "%MANAGER_PS1%"
) else (
  start "" "%PRISM_BIN%" manage
)
"""


def _manage_bat_body(api_base: str) -> str:
    return f"""@echo off
setlocal EnableExtensions
title Prism Bridge Manager

set "PRISM_API={api_base}"
set "PRISM_BIN=%USERPROFILE%\\.prism\\bin\\prism-bridge.exe"
set "MANAGER_PS1=%USERPROFILE%\\.prism\\bin\\prism-manager.ps1"

if not exist "%PRISM_BIN%" (
  echo.
  echo  Prism Bridge is not installed yet.
  echo  Open the Prism web app and click Connect to install.
  echo.
  pause
  exit /b 1
)

if not exist "%MANAGER_PS1%" (
  echo Installing manager assets...
)

"%PRISM_BIN%" manage
if errorlevel 1 (
  echo.
  echo  Could not open Bridge Manager.
  pause
  exit /b 1
)
"""


@bridge_assets_router.get("/bootstrap.sh")
async def bootstrap_shell_script(
    code: str = Query(..., min_length=9, max_length=9),
    api: str = Query(..., alias="api"),
) -> PlainTextResponse:
    """One-shot install script: download Bridge, install, pair, hooks (macOS/Linux)."""
    api_base = api.rstrip("/")
    return PlainTextResponse(
        _bootstrap_sh_body(api_base, code),
        media_type="text/x-shellscript",
        headers={"Content-Disposition": 'attachment; filename="Install-Prism-Bridge.sh"'},
    )


@bridge_assets_router.get("/bootstrap.bat")
async def bootstrap_windows_batch(
    code: str = Query(..., min_length=9, max_length=9),
    api: str = Query(..., alias="api"),
) -> PlainTextResponse:
    """One-shot Windows installer: download Bridge, install, pair, hooks."""
    api_base = api.rstrip("/")
    return PlainTextResponse(
        _bootstrap_bat_body(api_base, code),
        media_type="application/x-bat",
        headers={"Content-Disposition": 'attachment; filename="Install-Prism-Bridge.bat"'},
    )


@bridge_assets_router.get("/manage.bat")
async def manage_windows_batch(
    api: str = Query(..., alias="api"),
) -> PlainTextResponse:
    """Windows Bridge manager — status display and disconnect button."""
    api_base = api.rstrip("/")
    return PlainTextResponse(
        _manage_bat_body(api_base),
        media_type="application/x-bat",
        headers={"Content-Disposition": 'attachment; filename="Manage-Prism-Bridge.bat"'},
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
"""
    return PlainTextResponse(
        script,
        media_type="text/x-shellscript",
        headers={"Content-Disposition": 'attachment; filename="Install-Prism-Bridge.command"'},
    )
