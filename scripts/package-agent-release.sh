#!/usr/bin/env bash
set -euo pipefail

PLATFORM="${1:-}"
VERSION="${2:-}"

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
AGENT_DIR="$ROOT/agent"
RELEASES_DIR="$ROOT/releases/agent"

if [[ -z "$VERSION" ]]; then
  VERSION="$(tr -d '[:space:]' < "$AGENT_DIR/VERSION")"
fi

if [[ -z "$PLATFORM" ]]; then
  case "$(uname -s)/$(uname -m)" in
    Darwin/arm64) PLATFORM="darwin-arm64" ;;
    Darwin/x86_64) PLATFORM="darwin-amd64" ;;
    Linux/x86_64) PLATFORM="linux-amd64" ;;
    Linux/aarch64) PLATFORM="linux-arm64" ;;
    *) echo "Pass platform explicitly: windows-amd64 | darwin-arm64 | darwin-amd64 | linux-amd64"; exit 1 ;;
  esac
fi

case "$PLATFORM" in
  windows-amd64) WAILS_PLATFORM="windows/amd64" ;;
  darwin-arm64) WAILS_PLATFORM="darwin/arm64" ;;
  darwin-amd64) WAILS_PLATFORM="darwin/amd64" ;;
  linux-amd64) WAILS_PLATFORM="linux/amd64" ;;
  *) echo "Unknown platform: $PLATFORM"; exit 1 ;;
esac

if ! command -v wails >/dev/null 2>&1; then
  echo "Install Wails: go install github.com/wailsapp/wails/v2/cmd/wails@latest"
  exit 1
fi

cd "$AGENT_DIR"
go mod tidy
wails build -clean -platform "$WAILS_PLATFORM"

GOOS="$(echo "$WAILS_PLATFORM" | cut -d/ -f1)"
GOARCH="$(echo "$WAILS_PLATFORM" | cut -d/ -f2)"
EXT=""
if [[ "$GOOS" == "windows" ]]; then EXT=".exe"; fi
CGO_ENABLED=0 GOOS="$GOOS" GOARCH="$GOARCH" go build -o "build/bin/prism-agent${EXT}" ./cmd/prism-agent
CGO_ENABLED=0 GOOS="$GOOS" GOARCH="$GOARCH" go build -o "build/bin/prism-mcp${EXT}" ./cmd/prism-mcp

BIN_DIR="$AGENT_DIR/build/bin"
if [[ ! -d "$BIN_DIR" ]]; then
  echo "Build output not found: $BIN_DIR"
  exit 1
fi

mkdir -p "$RELEASES_DIR"
ARCHIVE_NAME="PrismAgent-${VERSION}-${PLATFORM}.zip"
ARCHIVE_PATH="$RELEASES_DIR/$ARCHIVE_NAME"
rm -f "$ARCHIVE_PATH"
(
  cd "$BIN_DIR"
  zip -r "$ARCHIVE_PATH" .
)

SHA256="$(sha256sum "$ARCHIVE_PATH" | awk '{print $1}')"
SIZE="$(wc -c < "$ARCHIVE_PATH" | tr -d ' ')"

python3 - <<PY
import json
from datetime import date
from pathlib import Path

manifest_path = Path("$RELEASES_DIR/manifest.json")
manifest = {
    "version": "$VERSION",
    "released_at": date.today().isoformat(),
    "notes": "Prism Agent desktop app for local code indexing.",
    "artifacts": [],
}
if manifest_path.is_file():
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

artifacts = [a for a in manifest.get("artifacts", []) if a.get("platform") != "$PLATFORM"]
artifacts.append({
    "platform": "$PLATFORM",
    "arch": "$PLATFORM".split("-")[-1],
    "filename": "$ARCHIVE_NAME",
    "size_bytes": int("$SIZE"),
    "sha256": "$SHA256",
})
manifest["version"] = "$VERSION"
manifest["artifacts"] = artifacts
manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
PY

echo "Packaged $ARCHIVE_PATH ($SIZE bytes)"
echo "Updated $RELEASES_DIR/manifest.json"
