#!/usr/bin/env sh
set -e

cd "$(dirname "$0")/.."

docker compose up -d postgres
docker compose --profile test run --rm --build backend-test
