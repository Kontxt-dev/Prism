# Enrichment pipeline deploy and rollback

## Deploy sequence

1. Deploy code with `ENRICHMENT_LEGACY_SEQUENTIAL_ENABLED=true` if in-flight sequential `ENRICH_QUEUE` jobs exist (Stardust re-enrich on old path).
2. Drain or wait for legacy `chunk_contexts` / `chunk_embeddings` sequential jobs to finish.
3. Set `ENRICHMENT_LEGACY_SEQUENTIAL_ENABLED=false` (default).
4. Recreate workers (env changes require recreate, not plain restart):
   `docker compose up -d --scale index-worker=3 index-worker`
5. Optionally run incremental re-enrich per project (`POST .../reenrich-context`) or wait for the next index.

## Production tuning (large repos ~2000 files)

Recommended starting point in `backend/.env` (comment out old values, add new lines):

- `LLM_MAX_CONCURRENT=24`
- `LLM_MAX_RPM=200`
- `ENRICH_LLM_MAX_CONCURRENT=24`
- `ENRICH_LLM_MAX_RPM=200`
- `ENRICH_LLM_RPM_WAIT_MAX_SEC=30` (optional; enrich pool RPM wait)
- `ENRICH_LLM_429_BACKOFF_BASE_SEC=2` / `ENRICH_LLM_429_BACKOFF_MAX_SEC=60` / `ENRICH_LLM_429_MAX_RETRIES=6`
- `ENRICH_LLM_QUOTA_COOLDOWN_SEC=90`
- `ENRICH_WORKER_CONCURRENCY=12`
- `ENRICH_CONTEXT_WORKER_RATIO=0.67` (or explicit `ENRICH_CONTEXT_WORKER_SLOTS=8`)
- `ENRICH_EMBEDDING_CHUNK_SIZE=64`
- `ENRICH_EMBED_MICRO_BATCH=64`
- `CONTEXTUAL_ENRICHMENT_BATCH_CHUNKS=16`
- `CONTEXTUAL_ENRICHMENT_FILE_BATCH=4`
- `CONTEXTUAL_ENRICHMENT_PARALLEL_FILES=3`
- `FORCE_CONTEXTUAL_REENRICH=false`

Scale workers: `docker compose up -d --scale index-worker=3 index-worker`

**LLM routing:**
- Chat / retrieval judge: `LLM_API_KEY` + `get_llm_gateway()`
- Index-time chunk context + symbol summaries: `ENRICH_LLM_*` (falls back to `LLM_API_KEY`) via `get_enrich_llm_gateway()`
- Retrieval internal calls: `RETRIEVAL_LLM_API_KEY` (optional isolation)

## Verify after index

Run the acceptance script (from `backend/` or inside a container with DB access):

```bash
python scripts/verify_enrichment_acceptance.py --project-id <uuid>
```

Manual checklist (same gates):

- `index_status == ready_semantic`
- Chunk contexts: `failed=0`, `skipped` only for intentionally skipped paths
- `semantic_lag == 0`
- Logs: no sustained `llm.provider_quota_exhausted` without recovery
- Spot-check random chunks: `model_context` non-empty

## Rollback

| Symptom | Action |
|---------|--------|
| Too many Vertex 429s | Lower `ENRICH_LLM_MAX_RPM` to 120; scale to 2 index-workers |
| `chunks_failed > 0` | Lower `CONTEXTUAL_ENRICHMENT_BATCH_CHUNKS` to 14 |
| Context pipeline issues | `CONTEXTUAL_ENRICHMENT_ENABLED=false` — raw embed path (pre-Phase-3) |
| Need old sequential re-enrich | `ENRICHMENT_LEGACY_SEQUENTIAL_ENABLED=true` + recreate worker |
| Stuck after deploy | Recreate `index-worker`; stale recovery requeues via `schedule_semantic_enrichment` |
