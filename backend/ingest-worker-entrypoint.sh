#!/bin/sh
set -e
alembic upgrade head
exec python -m app.index.ingest_worker
