#!/usr/bin/env bash
# Build Bridge binaries for all platforms (requires Go 1.22+).
set -euo pipefail
cd "$(dirname "$0")/../bridge"
go mod tidy
make build-all
echo "→ Binaries in bridge/dist/"
