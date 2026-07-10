#!/usr/bin/env sh
# Drop Postgres data and re-apply the auth-only schema (required after migration squash).
set -e

cd "$(dirname "$0")/.."

echo "Stopping services and removing postgres volume..."
docker compose down -v

echo "Starting postgres..."
docker compose up -d postgres

echo "Waiting for postgres..."
until docker compose exec -T postgres pg_isready -U "${POSTGRES_USER:-prism}" >/dev/null 2>&1; do
  sleep 1
done

echo "Applying migrations..."
docker compose run --rm backend alembic upgrade head

echo "Done. Start the stack with: docker compose up"
