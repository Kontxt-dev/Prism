#!/bin/bash
# Watch a Jira/Notion/Linear sync job's live progress and flag real hangs.
#
# Usage: ./watch_sync.sh <jira|notion|linear>
#
# Polls project_bindings + the latest sync_job every 5s. Prints a line only
# when progress changes or something needs attention. Flags a STALL only
# when progress is frozen for ~60s AND a DB connection has sat idle-in-
# transaction that long AND there's been zero Voyage/Qdrant/Jira/Notion API
# activity in that window — a single slow item can freeze the counter for a
# bit without being a real hang, so all three conditions must hold.

set -uo pipefail

PROVIDER="${1:?Usage: watch_sync.sh <jira|notion|linear>}"
POLL_INTERVAL=5
STALL_THRESHOLD_POLLS=12   # ~60s of frozen progress before checking for a real hang
IDLE_TX_SECONDS=55

last_completed="__init__"
stall_polls=0

echo "Watching '$PROVIDER' sync (Ctrl+C to stop)..."

while true; do
  row=$(docker exec prism-postgres-1 psql -U prism -d prism -t -A -F'|' -c "
    SELECT sj.status, pb.sync_stage, pb.sync_progress_completed, pb.sync_progress_total, sj.error
    FROM project_bindings pb
    LEFT JOIN sync_jobs sj ON sj.binding_id = pb.id
    WHERE pb.provider = '$PROVIDER'
    ORDER BY sj.created_at DESC
    LIMIT 1;
  ")

  status=$(echo "$row" | cut -d'|' -f1)
  stage=$(echo "$row" | cut -d'|' -f2)
  completed=$(echo "$row" | cut -d'|' -f3)
  total=$(echo "$row" | cut -d'|' -f4)
  err=$(echo "$row" | cut -d'|' -f5)
  ts=$(date +"%H:%M:%S")

  if [ "$status" = "completed" ]; then
    echo "[$ts] DONE — completed. stage=$stage progress=${completed:-0}/${total:-?}"
    break
  fi
  if [ "$status" = "failed" ]; then
    echo "[$ts] FAILED — $err"
    break
  fi

  if [ "$completed" = "$last_completed" ]; then
    stall_polls=$((stall_polls + 1))
  else
    stall_polls=0
    last_completed="$completed"
    echo "[$ts] progress: ${completed:-0}/${total:-?} (stage=${stage:-?}, status=${status:-?})"
  fi

  if [ "$stall_polls" -ge "$STALL_THRESHOLD_POLLS" ]; then
    idle_tx=$(docker exec prism-postgres-1 psql -U prism -d prism -t -A -c "
      SELECT count(*) FROM pg_stat_activity
      WHERE datname='prism' AND state='idle in transaction'
        AND now()-query_start > interval '${IDLE_TX_SECONDS} seconds';
    ")
    recent_activity=$(docker logs prism-backend-1 --since "${IDLE_TX_SECONDS}s" 2>&1 | grep -cE "voyageai|qdrant:6333|api.atlassian.com|api.notion.com")
    if [ "${idle_tx:-0}" -gt 0 ] && [ "${recent_activity:-0}" -eq 0 ]; then
      echo "[$ts] STALL DETECTED: no progress for $((stall_polls * POLL_INTERVAL))s, $idle_tx idle-in-transaction connection(s) >${IDLE_TX_SECONDS}s, zero external API activity"
      echo "  known cause: voyageai SDK client has no timeout and can hang indefinitely on a stalled connection."
      echo "  recovery: touch a backend .py file (e.g. 'docker exec prism-backend-1 touch /app/app/main.py') to force uvicorn's reloader to restart the process, then reconcile the stuck sync_jobs/project_bindings rows."
      break
    else
      echo "[$ts] no progress for $((stall_polls * POLL_INTERVAL))s but activity=$recent_activity idle_tx=$idle_tx -- likely a slow item, continuing"
      stall_polls=0
    fi
  fi

  sleep "$POLL_INTERVAL"
done
