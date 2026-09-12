#!/bin/sh
set -e
exec python -m app.index.ingest_worker
