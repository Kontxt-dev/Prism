# Prism Indexing Architecture

## Overview

Prism's indexing system processes code from the agent through a multi-stage pipeline that transforms raw file content into searchable structural and semantic representations. This document describes the architecture, data flow, and reliability mechanisms.

## System Components

### 1. Agent (Go)
- **Location**: `agent/internal/agent/runtime.go`
- **Purpose**: Scans local filesystem and pushes batches to backend
- **Batching**: 
  - Max 25 files per batch (reduced from 50)
  - Max 2MB per batch (reduced from 5MB)
  - Prevents timeout issues and improves parallelism

### 2. Backend API (Python/FastAPI)
- **Location**: `backend/app/api/routes/intelligence.py`
- **Endpoints**:
  - `POST /api/v1/intelligence/index/batch` - Accepts agent batches
  - `POST /api/v1/intelligence/index/complete` - Marks upload complete
- **Action**: Enqueues batches to Redis structural queue

### 3. Structural Worker (Python/asyncio)
- **Location**: `backend/app/index/structural_queue.py`
- **Purpose**: Processes structural indexing (parsing, symbol extraction)
- **Concurrency**: Event loop + thread pool for CPU-bound work
- **Key Features**:
  - Atomic pending tracking with Redis SETs
  - Soft job deadlines (configurable timeout)
  - Always-on watchdog for recovery
  - Metrics emission

### 4. Enrichment Worker (Python/asyncio)
- **Location**: `backend/app/index/enrichment_queue.py`
- **Purpose**: Adds semantic embeddings and summaries
- **Trigger**: Automatically scheduled after structural queue drains

## Data Flow

```
Agent → API → Redis Stream → Structural Worker → SQLite intelligence.db
                                      ↓
                              Enrichment Worker → Qdrant
```

### Detailed Pipeline

1. **Agent Batching**
   - Agent scans filesystem
   - Groups files into batches (≤25 files, ≤2MB)
   - Computes merkle root for deduplication
   - POSTs batches to `/intelligence/index/batch`

2. **API Enqueuing**
   - Validates user/project authorization
   - Enqueues to `index:structural:queue` Redis stream
   - Adds message ID to `index:structural:pending_set:{pid}:{gen}` Redis SET
   - Returns 202 Accepted

3. **Structural Processing**
   - Worker reads from stream via `XREADGROUP`
   - Offloads parsing to thread pool (`asyncio.to_thread`)
   - Tree-sitter parses code → symbols/edges
   - Applies batch to `intelligence.db` (thread-pooled SQLite)
   - Removes message ID from pending SET
   - ACKs message

4. **Enrichment Trigger**
   - After structural completes, checks:
     - Pending SET cardinality == 0?
     - Upload marked complete?
   - If both true, schedules enrichment job

5. **Semantic Enrichment**
   - Generates embeddings (Voyage/Jina)
   - Writes vectors to Qdrant
   - Updates project status to `ready_semantic`

## Reliability Mechanisms

### Atomic Pending Tracking
- **Problem**: Counter-based tracking (INCR/DECR) drifts on worker crashes
- **Solution**: Redis SET per (project, generation)
  - `SADD` when message enqueued
  - `SREM` when job completes (success or permanent fail)
  - `SCARD` for accurate pending count
  - No drift: SET membership is atomic

### Thread Offloading
- **Problem**: CPU-bound ops (tree-sitter, SQLite) block event loop
- **Solution**: `asyncio.to_thread` wraps sync operations
  - `ScanService().build_payload_from_contents()`
  - `IngestService().apply_structural_batch()`
  - Keeps event loop responsive, enables concurrency

### Recovery with Batch Ledger
- **Problem**: Duplicate applies after recovery
- **Solution**: Check `sync_batch_ledger` before re-apply
  - Recovery queries ledger: `has_batch_applied(project, source, batch_seq)`
  - If already applied, removes from pending SET and ACKs
  - Prevents double-indexing

### Always-On Watchdog
- **Problem**: Idle-only recovery misses stuck jobs
- **Solution**: Background task runs every 60s (configurable)
  - Calls `XAUTOCLAIM` to reclaim stuck messages
  - Emits queue metrics (lag, DLQ depth)
  - Independent of worker idle state

### Soft Job Deadlines
- **Problem**: Hung jobs block workers indefinitely
- **Solution**: `asyncio.wait_for` wrapper with timeout
  - Default: 300s (configurable via `STRUCTURAL_JOB_TIMEOUT_SEC`)
  - On timeout: job sent to DLQ after max retries
  - Visible timeout error in logs and DLQ payload

### Configurable Timeouts
- **Settings** (`backend/app/config.py`):
  - `REDIS_SOCKET_TIMEOUT_SEC=10` - Redis connection timeout
  - `STRUCTURAL_JOB_TIMEOUT_SEC=300` - Per-job processing timeout
  - `STRUCTURAL_RECOVER_IDLE_MS=60000` - XAUTOCLAIM idle threshold
  - `STRUCTURAL_WATCHDOG_INTERVAL_SEC=60` - Watchdog check frequency

## Observability

### Metrics (Prometheus format)
Emitted as structured logs, scrapable by Prometheus:

- `prism_structural_queue_lag_total` - XPENDING count
- `prism_structural_pending_set_size` - SCARD of pending SET
- `prism_structural_dlq_depth_total` - Dead letter queue depth
- `prism_structural_batch_latency_seconds` - Enqueue to completion time
- `prism_structural_batches_processed_total` - Success counter
- `prism_structural_batches_failed_total` - Failure counter

### Health Endpoint
- **URL**: `GET /health`
- **Response**:
  ```json
  {
    "status": "ok",
    "service": "Prism",
    "version": "0.1.0",
    "indexing": {
      "queue_lag": 5,
      "queue_length": 12,
      "dlq_depth": 0,
      "status": "healthy"
    }
  }
  ```
- **Status Logic**:
  - `healthy`: DLQ depth < 10
  - `degraded`: DLQ depth ≥ 10

### Log Events
Key structured log events to monitor:

- `index.structural.worker_started` - Worker initialized
- `index.structural.watchdog_started` - Watchdog running
- `index.structural.timeout` - Job exceeded deadline
- `index.structural.dlq` - Job sent to DLQ after max retries
- `index.structural.recovered` - Stuck messages reclaimed
- `index.structural.already_applied` - Recovery skipped duplicate
- `metrics.emit` - Metric value emitted

## Testing

### Contract Tests
**File**: `backend/tests/test_structural_pending_set.py`

Covers all drift scenarios:
- Enqueue adds to pending SET
- Process removes from pending SET
- Retry updates pending SET (remove old, add new)
- Recovery checks SET membership
- Concurrent workers don't cause drift
- Worker crash recovery

### Stress Tests
**File**: `backend/tests/test_structural_stress.py`

Validates production scenarios:
- 250+ files across 5 batches
- Timeout handling and retry
- Concurrent worker processing
- Recovery after partial failure

## Performance Tuning

### Batch Size
- **Agent**: 25 files / 2MB per batch
- **Rationale**: 
  - Prevents timeout on large files
  - Increases parallelism (more batches)
  - Better progress granularity

### Worker Concurrency
- Structural worker: Single-threaded event loop + thread pool
- Enrichment worker: Configurable via `ENRICH_WORKER_CONCURRENCY` (default: 4)

### SQLite Tuning
- WAL mode enabled
- Busy timeout: 30s
- Thread-safe mode (`check_same_thread=False`)

## Known Limitations

1. **Single Structural Worker**: Currently one worker process. For higher throughput, deploy multiple workers (each with unique consumer name).

2. **No Cross-Project Lock**: Concurrent batches for the same project can race in SQLite. Optional fix: per-project Redis lock (not yet implemented).

3. **Fixed Retry Policy**: 3 retries with exponential backoff (5s, 30s, 120s). Not configurable.

4. **Memory Pressure**: Large files (>2MB) can cause memory spikes during parsing. Agent batch size mitigates this.

## Future Enhancements

1. **WORKER_TYPE env split**: Separate processes for structural vs. scan workers
2. **Per-project apply lock**: Redis lock to prevent concurrent SQLite races
3. **Dynamic timeout**: Adjust timeout based on file count/size
4. **Backpressure**: Pause agent uploads when queue depth exceeds threshold
5. **Priority queue**: High-priority projects jump the queue
