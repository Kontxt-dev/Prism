#!/usr/bin/env sh
set -e

cd "$(dirname "$0")/.."

./scripts/compose.sh up -d postgres
./scripts/compose.sh --profile test run --rm --build backend-test
