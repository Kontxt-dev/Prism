# Codebase Indexing — Current Architecture

> **Status:** Production-hardening Phase E (evaluation & continuous quality)
> **Last updated:** 2026-07-15

## Overview

Prism indexes connected codebases so tasks can target **real files, symbols, and line spans**.

Three ingest paths converge on the same structural + semantic pipeline:

| Mode | Who reads files | `source_stream` |
|------|-----------------|-----------------|
| **Agent** | Go desktop agent uploads content hashes + file bytes | `agent` |
| **GitHub** | Backend clones/pulls repo and scans on disk | `github` |
| **Local/manual** | Backend scans a mounted workspace path | `local` |

## Pipeline

```text
Inventory (canonical scanner)
  → tree-sitter parse → symbols / edges / AST code chunks
  → versioned apply_batch (ledger per stream)
  → optional replace_snapshot (retire stale rows)
  → Redis enrichment: summaries → embeddings (symbols) → chunk_embeddings → graph
  → multi-channel retrieval (exact/path/sparse/lexical/dense/graph)
  → ready_semantic
```

### Status lifecycle

`pending` → `indexing_structural` → `ready_structural` (brief) → `indexing_semantic` → `ready_semantic`

Also: `failed`, `cancelled`.

## Phase A–D (summary)

- **A:** Versioned snapshots, body/chunks, scanner parity, Qdrant safety
- **B:** Durable `IndexJob` + Redis scan queue + commit-delta + GitHub webhook
- **C:** `file_class`, receiver/scope, implements/exports, precise JSON refs
- **D:** Query classification + weighted RRF + hierarchy + rerank + diversity

## Phase E — evaluation & continuous quality

Offline localization harness under `app/intelligence/eval`:

| Piece | Role |
|-------|------|
| `dataset.py` | Load typed cases (`feature`, `stack_trace`, `identifier`, `config`, `architecture`, `issue_pr`, `refactor`) |
| `runner.py` | Index suite `src/`, run multi-channel search, aggregate P/R/MRR/file-recall + class accuracy |
| `compare.py` | Diff against committed `baseline.json`; fail on regressions |
| `parity.py` | Go↔Python language map + ignore-dir policy parity |
| CLI | `python -m app.intelligence.eval --suite … [--baseline …] [--write-baseline …]` |

### Suite location

`backend/tests/fixtures/eval_suite/` — cases + source tree + `baseline.json`.

### Gates (absolute floors)

- Symbol recall@k ≥ 0.55
- File recall@k ≥ 0.70
- MRR ≥ 0.50
- Query-class accuracy ≥ 0.70
- Stack-trace file recall ≥ 0.85
- Baseline non-regression (≤ 0.03 absolute drop)

### How to run

```bash
# Prefer docker test image
docker compose --profile test run --rm backend-test \
  sh -c "python -m app.intelligence.eval --suite /app/tests/fixtures/eval_suite --baseline /app/tests/fixtures/eval_suite/baseline.json"

# Or helper
./scripts/run-eval.sh
```

Refresh baseline only after intentional retrieval improvements:

```bash
python -m app.intelligence.eval --suite tests/fixtures/eval_suite --write-baseline tests/fixtures/eval_suite/baseline.json
```

## Workers

| Service | Role |
|---------|------|
| `backend` | API; enqueues GitHub/local scans |
| `structural-worker` | Structural batch queue + `index:scan:queue` |
| `index-worker` | Concurrent semantic queues (`restart: unless-stopped`) |

### Enrichment reliability

Semantic enrichment is **entity-scoped, content-addressed, and resumable**:

1. `index:enrich:summaries` — only symbols whose summaries are pending
2. `index:enrich:symbols` — only symbols whose embed text changed
3. `index:enrich:chunks` — only new/changed AST chunks
4. `index:enrich:graph` — waits for `semantic_lag == 0`, then finalizes

Redis pending sets coalesce duplicate entity jobs. Qdrant point IDs and cache keys are
stable, so retries are idempotent. Worker startup and the stale-heartbeat watchdog
reconstruct pending jobs from SQLite entity state after a crash.

Embeddings are cached by `(model, embed_text_hash)` and summaries by a
model/prompt-aware context hash. Re-indexing unchanged code therefore performs no
model inference. A changed summary marks only its symbol vector stale. Cache growth
is bounded by `EMBEDDING_CACHE_MAX_ENTRIES` and `SUMMARY_CACHE_MAX_ENTRIES`.

FastEmbed calls are micro-batched (`ENRICH_EMBED_MICRO_BATCH`, default 16) to bound RAM. Stale heartbeats are requeued by the enrichment watchdog. The embedding model is baked into the production image so workers do not block on Hugging Face mid-job.

The dedicated worker runs `ENRICH_WORKER_CONCURRENCY` queue consumers (default 4)
inside one container. This shares one model instance and avoids unsafe multi-container
access to the SQLite intelligence store. SQLite uses WAL plus a 30-second busy timeout.

Progress (`enrichment_completed` / `enrichment_total`) increments as symbols/chunks are processed. `semantic_lag` is the correctness gate: the project becomes `ready_semantic` only when no required summary or vector remains.

### Delta behavior

- Agent: normalized LF hashes + Merkle root; unchanged trees send no batch and do
  not increment generation. Watch events coalesce for 30 seconds.
- GitHub: unchanged HEAD is skipped. Changed HEADs use `git diff --name-status`;
  if the prior shallow commit cannot be fetched, indexing safely falls back to a
  full snapshot.
- Hybrid: normalized hashes prevent Windows CRLF/Linux LF false differences.
  Local-ahead paths remain authoritative while remote deltas update other paths.

## Known remaining work

- Learned sparse models (SPLADE) / Zoekt for huge monorepos
- Cross-encoder reranker
- Full SCIP protobuf ingest
- Postgres migration of intelligence store
- Grow eval suite with real org issue→PR traces
