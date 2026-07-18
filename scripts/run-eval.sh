#!/usr/bin/env sh
# Run Phase E offline eval suite (lexical multi-channel) and compare to baseline.
set -e
cd "$(dirname "$0")/.."

SUITE="backend/tests/fixtures/eval_suite"
BASELINE="$SUITE/baseline.json"

if [ -f docker-compose.yml ]; then
  docker compose --profile test run --rm backend-test \
    sh -c "python -m app.intelligence.eval --suite /app/tests/fixtures/eval_suite --baseline /app/tests/fixtures/eval_suite/baseline.json --tolerance 0.03"
else
  cd backend
  python -m app.intelligence.eval --suite tests/fixtures/eval_suite --baseline tests/fixtures/eval_suite/baseline.json --tolerance 0.03
fi
