#!/usr/bin/env sh
set -e
cd "$(dirname "$0")/.."
if ! command -v wails >/dev/null 2>&1; then
  echo "Install Wails: go install github.com/wailsapp/wails/v2/cmd/wails@latest"
  exit 1
fi
cd agent
go mod tidy
wails build -clean
echo "Built: agent/build/bin/"
