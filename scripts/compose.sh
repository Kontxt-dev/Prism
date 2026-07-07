#!/usr/bin/env sh
# Wrapper so docker compose picks up backend/.env for variable substitution
# (e.g. WORKSPACE_HOST_PATH volume mounts).
#
# Usage:
#   ./scripts/compose.sh up -d
#   ./scripts/compose.sh logs -f backend
set -e
cd "$(dirname "$0")/.."
exec docker compose --env-file backend/.env "$@"
