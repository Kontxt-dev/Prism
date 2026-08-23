# Indexing Operations Runbook

This runbook provides step-by-step procedures for diagnosing and resolving indexing issues in production.

## Table of Contents

1. [Quick Diagnostics](#quick-diagnostics)
2. [Common Issues](#common-issues)
3. [Recovery Procedures](#recovery-procedures)
4. [Monitoring & Alerts](#monitoring--alerts)
5. [Emergency Procedures](#emergency-procedures)

---

## Quick Diagnostics

### Check System Health

```bash
# Check health endpoint
curl http://localhost:8000/health | jq

# Expected healthy output:
# {
#   "status": "ok",
#   "indexing": {
#     "queue_lag": 0,
#     "queue_length": 0,
#     "dlq_depth": 0,
#     "status": "healthy"
#   }
# }
```

### Check Project Status

```bash
# Get project from database
docker exec -it prism-backend-1 bash
python -c "
import asyncio
from uuid import UUID
from app.db.session import async_session_factory
from app.repositories.project_repository import ProjectRepository

async def check():
    async with async_session_factory() as session:
        repo = ProjectRepository(session)
        project = await repo.get_by_id(UUID('YOUR_PROJECT_ID'))
        print(f'Status: {project.index_status}')
        print(f'Error: {project.index_error}')
        print(f'Files: {project.file_count}')
        print(f'Symbols: {project.symbol_count}')
        print(f'Generation: {project.index_generation}')

asyncio.run(check())
"
```

### Check Redis Queue State

```bash
# Connect to Redis
docker exec -it prism-redis-1 redis-cli

# Check queue length
XLEN index:structural:queue

# Check pending messages
XPENDING index:structural:queue index:structural:group

# Check DLQ depth
XLEN index:structural:dlq

# Check pending SET for a project (replace with actual project ID and generation)
SCARD index:structural:pending_set:YOUR_PROJECT_ID:1

# Check if upload is marked complete
EXISTS index:structural:upload_done:YOUR_PROJECT_ID:1
```

### Check Worker Logs

```bash
# Structural worker logs
docker logs prism-structural-worker-1 --tail 100 -f

# Look for:
# - "index.structural.worker_started"
# - "index.structural.watchdog_started"
# - "index.structural.timeout"
# - "index.structural.dlq"
# - "index.structural.recovered"
```

---

## Common Issues

### Issue 1: Project Stuck at `indexing_structural`

**Symptoms**:
- Project status is `indexing_structural` for > 5 minutes
- No recent log activity from structural worker
- Pending SET is non-zero

**Diagnosis**:

```bash
# 1. Check pending count
redis-cli SCARD index:structural:pending_set:PROJECT_ID:GEN

# 2. Check if messages are in the queue
redis-cli XLEN index:structural:queue

# 3. Check for stuck messages
redis-cli XPENDING index:structural:queue index:structural:group
```

**Root Causes**:
1. Worker crashed and didn't remove from pending SET
2. Job exceeded timeout and was not retried
3. Messages stuck in XPENDING (not ACKed)

**Resolution**:

```bash
# The watchdog should auto-recover after 60s
# If not, manually trigger recovery:

docker exec -it prism-structural-worker-1 python -c "
import asyncio
from app.index.structural_queue import _recover_stuck_messages

asyncio.run(_recover_stuck_messages())
"

# If recovery doesn't help, check DLQ for failed messages:
redis-cli XLEN index:structural:dlq

# Inspect DLQ messages:
redis-cli XREAD COUNT 10 STREAMS index:structural:dlq 0-0
```

### Issue 2: High DLQ Depth (>10 messages)

**Symptoms**:
- `/health` reports `status: degraded`
- `dlq_depth` > 10
- Projects show `index_status: failed`

**Diagnosis**:

```bash
# Read DLQ messages
redis-cli XREAD COUNT 10 STREAMS index:structural:dlq 0-0

# Look for "final_error" field in payload
```

**Common Errors**:
- `Job timeout after 300s` - Job took too long
- `RuntimeError: Cannot restore GitHub baseline` - Clone unavailable
- `sqlite3.OperationalError: database is locked` - SQLite contention

**Resolution**:

1. **Timeout errors**: Increase `STRUCTURAL_JOB_TIMEOUT_SEC` in `.env`
   ```bash
   STRUCTURAL_JOB_TIMEOUT_SEC=600
   docker-compose restart structural-worker
   ```

2. **SQLite contention**: Check for concurrent apply operations
   ```bash
   # Verify only one structural worker is running
   docker ps | grep structural-worker
   ```

3. **GitHub baseline error**: Verify clone directory exists
   ```bash
   docker exec prism-backend-1 ls -la /data/github-clones/
   ```

4. **Clear DLQ** (after fixing root cause):
   ```bash
   # Drain DLQ
   redis-cli XTRIM index:structural:dlq MAXLEN 0
   ```

### Issue 3: Pending Count Never Reaches Zero

**Symptoms**:
- Pending SET count stays at 1-2 even after batches processed
- Enrichment never triggers
- Agent reports "ready_structural" but backend shows "indexing_structural"

**Diagnosis**:

```bash
# Check pending SET members
redis-cli SMEMBERS index:structural:pending_set:PROJECT_ID:GEN

# Check if those messages exist in the stream
for msg_id in $(redis-cli SMEMBERS index:structural:pending_set:PROJECT_ID:GEN); do
  redis-cli XRANGE index:structural:queue $msg_id $msg_id
done
```

**Root Cause**: Orphaned message IDs in pending SET (message ACKed but not removed from SET)

**Resolution**:

```bash
# Manual cleanup: remove orphaned IDs
redis-cli DEL index:structural:pending_set:PROJECT_ID:GEN

# Force enrichment scheduling
docker exec -it prism-backend-1 python -c "
import asyncio
from uuid import UUID
from app.index.enrichment_queue import ensure_project_enrichment

asyncio.run(ensure_project_enrichment(
    UUID('PROJECT_ID'),
    index_generation=GEN,
    batch_seq=None
))
"
```

### Issue 4: Worker Appears Hung

**Symptoms**:
- Worker container running but not processing
- CPU usage near 0%
- No log output for several minutes

**Diagnosis**:

```bash
# Check if event loop is blocked
docker exec prism-structural-worker-1 ps aux

# Check if Python process is alive
docker exec prism-structural-worker-1 pgrep -a python

# Check last log timestamp
docker logs prism-structural-worker-1 --tail 1
```

**Root Cause**: Event loop blocked by sync operation that wasn't offloaded

**Resolution**:

```bash
# Restart worker (loses in-flight jobs, but they'll be recovered)
docker-compose restart structural-worker

# Watch for recovery logs
docker logs prism-structural-worker-1 -f | grep "recovered"
```

---

## Recovery Procedures

### Procedure 1: Reset Project Indexing

When a project is irrecoverably stuck:

```bash
# 1. Cancel active indexing
# (via agent or API - not shown here)

# 2. Clear Redis state
redis-cli DEL index:structural:pending_set:PROJECT_ID:GEN
redis-cli DEL index:structural:upload_done:PROJECT_ID:GEN

# 3. Reset project status in DB
docker exec -it prism-backend-1 python -c "
import asyncio
from uuid import UUID
from app.db.session import async_session_factory
from app.repositories.project_repository import ProjectRepository
from app.core.enums import IndexStatus

async def reset():
    async with async_session_factory() as session:
        repo = ProjectRepository(session)
        project = await repo.get_by_id(UUID('PROJECT_ID'))
        project.index_status = IndexStatus.INDEXING_STRUCTURAL.value
        project.index_error = None
        await session.commit()
        print('Reset complete')

asyncio.run(reset())
"

# 4. Trigger re-index from agent
```

### Procedure 2: Drain and Restart Queue

Emergency procedure to reset entire queue:

```bash
# ⚠️ WARNING: This loses all in-flight indexing jobs

# 1. Stop workers
docker-compose stop structural-worker index-worker

# 2. Drain queues
redis-cli XTRIM index:structural:queue MAXLEN 0
redis-cli XTRIM index:structural:dlq MAXLEN 0

# 3. Clear all pending SETs (requires scan)
for key in $(redis-cli --scan --pattern "index:structural:pending_set:*"); do
  redis-cli DEL $key
done

# 4. Restart workers
docker-compose start structural-worker index-worker

# 5. Re-index all projects from agents
```

### Procedure 3: Force Enrichment

If structural is complete but enrichment not triggered:

```bash
docker exec -it prism-backend-1 python -c "
import asyncio
from uuid import UUID
from app.index.enrichment_queue import schedule_project_enrichment

asyncio.run(schedule_project_enrichment(
    project_id=UUID('PROJECT_ID'),
    index_generation=GEN,
    batch_seq=None
))
"
```

---

## Monitoring & Alerts

### Enterprise metrics and SLOs

```bash
# Prometheus text exposition (queue lag, circuit breakers, retrieval counters)
curl -s http://localhost:8000/api/v1/health/metrics

# SLO snapshot (availability targets, open breakers)
curl -s http://localhost:8000/api/v1/health/slo | jq
```

Index publication uses an atomic snapshot state machine
(`receiving → structural_* → semantic_building → candidate_ready → published`).
Queries should read the last published snapshot only; structural-only publish is
allowed when semantic enrichment is degraded. Fail-closed gates block
`ready_semantic` on integrity failure, truncated scans, or unhealthy Zoekt.

### Pending-SET contract

Structural pending SET membership is removed only after successful apply or an
explicit requeue/DLQ handoff. Apply failures must not clear pending before a
replacement message_id is registered, or enrichment can start on a gapped ledger.


### Key Metrics to Alert On

1. **DLQ Depth > 10**
   - **Severity**: Warning
   - **Action**: Investigate DLQ errors, increase timeout if needed

2. **Queue Lag > 100**
   - **Severity**: Warning
   - **Action**: Check worker health, consider scaling

3. **Pending SET Drift**
   - **Metric**: `pending_set_size` stays constant > 10 minutes
   - **Severity**: Critical
   - **Action**: Check for worker crash, trigger recovery

4. **Batch Latency > 300s (p95)**
   - **Severity**: Warning
   - **Action**: Profile slow batches, optimize parsing

### Grafana Dashboard Queries

```promql
# Queue lag
prism_structural_queue_lag_total

# DLQ depth
prism_structural_dlq_depth_total

# Batch latency (p95)
histogram_quantile(0.95, prism_structural_batch_latency_seconds)

# Success rate
rate(prism_structural_batches_processed_total[5m]) /
  (rate(prism_structural_batches_processed_total[5m]) + 
   rate(prism_structural_batches_failed_total[5m]))
```

### Log Queries (for log aggregators)

```
# Find timeout errors
event:"index.structural.timeout"

# Find DLQ entries
event:"index.structural.dlq"

# Find recovery events
event:"index.structural.recovered"

# Find pending SET inconsistencies
event:"index.structural.recover_not_pending" OR 
event:"index.structural.recover_already_applied"
```

---

## Emergency Procedures

### Complete System Reset

⚠️ **DESTRUCTIVE**: Only use as last resort

```bash
# 1. Stop all services
docker-compose down

# 2. Clear Redis data
docker volume rm prism_redis_data

# 3. Clear intelligence databases
docker volume rm prism_intelligence_data

# 4. Start fresh
docker-compose up -d

# 5. All projects will need to re-index from agents
```

### Scale Workers

To handle high load:

```bash
# Add more structural workers (each gets unique consumer name)
docker-compose up -d --scale structural-worker=3

# Monitor distribution
redis-cli XINFO GROUPS index:structural:queue
```

### Bypass Structural Queue (Emergency)

If queue is completely broken, bypass to direct apply:

```python
# In backend API route (temporary patch)
# backend/app/api/routes/intelligence.py

@router.post("/index/batch-emergency")
async def emergency_batch(request: AgentBatchRequest):
    # Skip queue, apply directly
    service = ProjectService(ProjectRepository(session))
    await service.apply_agent_batch_internal(project, batch=request.batch)
    return {"status": "applied"}
```

---

## Configuration Reference

### Environment Variables

```bash
# Redis
REDIS_URL=redis://redis:6379/0
REDIS_SOCKET_TIMEOUT_SEC=10

# Structural Queue
STRUCTURAL_JOB_TIMEOUT_SEC=300
STRUCTURAL_RECOVER_IDLE_MS=60000
STRUCTURAL_WATCHDOG_INTERVAL_SEC=60

# Enrichment
ENRICH_WORKER_CONCURRENCY=4
ENRICH_STALE_AFTER_SEC=180
```

### Agent Configuration

```bash
# In agent settings (not environment variables)
maxBatchFiles=25
maxBatchBytes=2097152  # 2MB
```

---

## Appendix: Useful Commands

### Redis Stream Commands

```bash
# Consumer info
XINFO CONSUMERS index:structural:queue index:structural:group

# Claim stuck messages manually
XAUTOCLAIM index:structural:queue index:structural:group consumer-name 60000 0-0 COUNT 10

# Peek at pending messages
XPENDING index:structural:queue index:structural:group - + 10

# Read messages
XREADGROUP GROUP index:structural:group consumer-name COUNT 1 STREAMS index:structural:queue >
```

### Project Queries

```sql
-- Projects stuck in indexing
SELECT id, name, index_status, index_error, last_synced_at
FROM projects
WHERE index_status = 'indexing_structural'
  AND last_synced_at < NOW() - INTERVAL '10 minutes';

-- Projects with errors
SELECT id, name, index_status, index_error
FROM projects
WHERE index_status = 'failed'
ORDER BY updated_at DESC
LIMIT 10;
```

---

## Support Escalation

If issue persists after following this runbook:

1. Collect diagnostics:
   ```bash
   ./scripts/collect-diagnostics.sh PROJECT_ID > diagnostics.txt
   ```

2. Attach logs:
   - Structural worker logs (last 500 lines)
   - Backend API logs (last 500 lines)
   - Redis XINFO output
   - Project DB record

3. Create incident ticket with:
   - Project ID
   - Time indexing started
   - Expected vs. actual behavior
   - Steps already attempted
   - Diagnostics output
