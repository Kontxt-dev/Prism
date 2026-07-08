# Codebase Indexing — Design & Implementation

> **Status:** Shipped (fast scan + graph + retriever); deep scan optional via `GOOGLE_API_KEY`  
> **Last updated:** 2026-07-09  
> **Maps to:** F17 (registry), F18 (indexer), F19 (retriever), F20 (bridge sync)

---

## Overview

Prism indexes connected codebases so tasks can target **real files** instead of guessing paths. Indexing runs as **asyncio background tasks** in the FastAPI process (no Celery required for the indexer itself).

Two physical paths feed the same pipeline:

| Mode | When | Who reads files |
|------|------|-----------------|
| **Local** | Backend can read project root (Docker mount or native dev) | Python `scanner.scan_directory` |
| **Remote** | Backend cannot read host path (ngrok, cross-device) | Go Bridge `codescan.ScanDirectory` → `POST /api/v1/bridge/index/push` |

---

## Pipeline stages

```text
Stage 1 — Fast inventory     scanner.py / bridge codescan
         Walk tree, .gitignore, SHA-256 hash, language by extension

Stage 2 — Structural parse   structural_parser.py, symbol_extractor.py
         tree-sitter (when grammars available) + regex fallback
         Symbols, imports, path-based domain tags

Stage 2b — Dependency graph  graph_builder.py, import_resolver.py, graph_rebuild.py
         Import edges → project_edges table

Stage 2c — Stack detection   stack_detector.py
         Languages, frameworks, DB hints, monorepo flag → stack_json

         ↓ index_status = ready_fast

Stage 3 — LLM summaries      summarizer.py (optional, GOOGLE_API_KEY)
Stage 4 — Embeddings         chunker.py, embedder.py → Qdrant (optional)
         ↓ index_status = ready
```

**Design choices:**

- Stages 1–2 always run (no external API required).
- Stages 3–4 are **best-effort** when `GOOGLE_API_KEY` is set; failures are logged, not fatal.
- Incremental updates compare **content hash** — unchanged files are skipped for enrichment.
- Graph is rebuilt on full scan finalize; per-file updates patch edges for changed paths only.

---

## Index status lifecycle

| Status | Meaning |
|--------|---------|
| `pending` | Project registered, scan not started |
| `indexing_fast` | Stage 1–2 in progress |
| `ready_fast` | File inventory + symbols + graph ready |
| `indexing_deep` | Summaries / embeddings in progress |
| `ready` | Deep index complete |
| `failed` | Scan error stored in `index_error` |

Frontend polls active workspace / project list every ~5–8s for live updates.

---

## Local indexing flow

```text
Cursor opens workspace
  → Bridge hook → POST /api/v1/bridge/events (workspace_opened)
  → BridgeEventHandler auto-creates project (source=bridge)
  → path_mapper.to_container(host_root) → container root_path
  → IndexerService.enqueue_fast_scan(project_id, root_path, host_root)

If path_mapper.needs_remote_index(host, container) is False:
  → _fast_scan: scan_directory → parse → upsert → ready_fast
```

Manual connect: `POST /api/v1/registry/projects` with `name` + `root_path`.

Reindex: `POST /api/v1/registry/projects/{id}/reindex?deep=false`.

---

## Remote indexing flow

```text
needs_remote_index(host_root, container_root) == True
  → _await_remote_index: stack_json.pending_remote_scan = true
  → Bridge receives index_request in event response or heartbeat
  → remotindex.Run: scan host → batch push (max 150 files / 2MB per batch)
  → POST /api/v1/bridge/index/push (device_token auth)
  → IndexerService.ingest_remote_batch → same _upsert_scanned_files path

Incremental remote updates (file save):
  → Bridge daemon: remotindex.PushChangesForWorkspace (done=false)
  → Status stays ready_fast (does not flip back to indexing_fast)
```

---

## Incremental updates

| Event | Local path | Remote path |
|-------|------------|-------------|
| File saved | `file_changed` → `index_changed_file` | Bridge `PushFileChanges` |
| File deleted | `remove_indexed_paths` | Bridge `PushDeletedPaths` |
| Git commit | Full `enqueue_fast_scan` | Full remote scan via heartbeat |

---

## Retrieval (F19)

`POST /api/v1/registry/projects/{id}/relevant-files` with `{ "task": "..." }`.

Hybrid **RRF** (Reciprocal Rank Fusion):

1. Keyword score — path tokens, symbols, summary, domain
2. Qdrant semantic search (when API key + vectors exist)
3. Graph expansion — 2-hop neighbors from `project_edges`

Falls back to keyword-only when Qdrant unavailable.

---

## Key files

| File | Role |
|------|------|
| `backend/app/indexer/service.py` | Orchestrator |
| `backend/app/indexer/scanner.py` | Stage 1 (Python) |
| `backend/app/indexer/structural_parser.py` | Stage 2 parse |
| `backend/app/indexer/graph_builder.py` | Edge construction |
| `backend/app/indexer/retriever.py` | F19 hybrid search |
| `backend/app/bridge/event_handler.py` | F20 event → scan triggers |
| `backend/app/api/routes/registry.py` | F17 project API |
| `backend/app/api/routes/bridge_index.py` | Remote batch ingest |
| `backend/app/services/path_mapper.py` | Host ↔ container paths |
| `bridge/internal/codescan/` | Stage 1 (Go) |
| `bridge/internal/remotindex/push.go` | Remote batch upload |

---

## Configuration

| Variable | Purpose |
|----------|---------|
| `WORKSPACE_HOST_PATH` | Host path mounted into Docker |
| `WORKSPACE_CONTAINER_PATH` | Container mount point (default `/workspace`) |
| `GOOGLE_API_KEY` | Enables stages 3–4 |
| `QDRANT_URL` | Vector storage for embeddings |
| `SUMMARIZER_MODEL` / `EMBEDDING_MODEL` | LiteLLM model strings |

---

## Testing

```bash
# From repo root — requires Postgres on localhost:5432 (docker compose)
TEST_DATABASE_URL='postgresql+asyncpg://prism:prism@localhost:5432/prism' \
  ./scripts/test.sh

# Or unit tests only (no DB):
cd backend && .venv/bin/pytest tests/test_scanner.py tests/test_import_resolver.py \
  tests/test_graph_builder.py tests/test_structural_parser.py \
  tests/test_stack_detector.py tests/test_retriever.py tests/test_path_mapper.py -q
```

Coverage targets: `app/indexer/*`, `app/services/path_mapper.py`, registry + bridge index routes.

**Current baseline (2026-07-09):** ~58% line coverage on `app/indexer/*` with optional stages (embedder, summarizer) lower until `GOOGLE_API_KEY` integration tests are added.

---

## Known limitations

- Root `.gitignore` only (not nested per-directory rules).
- 2 MB max file size; 50k file soft cap in list queries.
- Import resolution is heuristic (no tsconfig/webpack alias support yet).
- F19.4 recency boost from bridge events not implemented.
- Dedicated `GET /bridge/status` not shipped — use connections heartbeat + active workspace API.
