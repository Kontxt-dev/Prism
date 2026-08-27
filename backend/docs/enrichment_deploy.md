# Enrichment pipeline deploy and rollback

## Deploy sequence

1. Deploy code with `ENRICHMENT_LEGACY_SEQUENTIAL_ENABLED=true` if in-flight sequential `ENRICH_QUEUE` jobs exist (Stardust re-enrich on old path).
2. Drain or wait for legacy `chunk_contexts` / `chunk_embeddings` sequential jobs to finish.
3. Set `ENRICHMENT_LEGACY_SEQUENTIAL_ENABLED=false` (default).
4. Restart `index-worker`: `docker compose up -d index-worker`
5. Optionally run incremental re-enrich per project (`POST .../reenrich-context`) or wait for the next index.

## Production tuning

See `backend/.env.example` — recommended starting point for large repos:

- `LLM_MAX_CONCURRENT=20`
- `LLM_MAX_RPM=300`
- `ENRICH_WORKER_CONCURRENCY=8`
- `ENRICH_EMBED_MICRO_BATCH=64`
- `CONTEXTUAL_ENRICHMENT_BATCH_CHUNKS=16`

Scale workers: `docker compose up -d --scale index-worker=2`

Enrichment LLM uses `RETRIEVAL_OPENROUTER_API_KEY` (separate from chat `OPENROUTER_API_KEY`).

## Rollback

| Symptom | Action |
|---------|--------|
| Context pipeline issues | `CONTEXTUAL_ENRICHMENT_ENABLED=false` — raw embed path (pre-Phase-3) |
| Need old sequential re-enrich | `ENRICHMENT_LEGACY_SEQUENTIAL_ENABLED=true` + restart worker |
| Stuck after deploy | Restart `index-worker`; stale recovery requeues via `schedule_semantic_enrichment` |

## Verify

- Fresh index: chunks reach `context_status IN (ready, skipped)` before `vector_status=ready`
- Project reaches `ready_semantic` without manual Re-enrich
- `semantic_lag` reaches 0
