# Retrieval Quality — Status & Handoff

Branch: `aman/context-retrieval-scaffold-mode`. Working notes for continuing the
Voyage rerank + `voyage-code-4` quality work.

## TL;DR

Repo-meta questions ("what is the stack", "what are the dependencies") now
answer correctly on both a React and a Python project, at `confidence 1.0`,
citing `package.json` / `Dockerfile` / `README.md`. A nonsense control query is
still correctly refused at `0.35`. 43 unit tests pass.

Code questions are now the **weakest** path and are where to pick up next — see
_Open work_. Chat and enhance-prompt endpoints remain unverified end to end, so
conversational quality specifically has not been measured.

## The core finding

The retrieval pipeline was tuned, commit by commit, against **one synthetic eval
suite**: 8 questions over a ~10-file fake repo at
`backend/app/intelligence/eval/suites/architecture_goldens/src/` about token
revocation and policy enforcement.

`backend/app/context/obligations.py` contains hardcoded rules naming symbols from
that fake repo (`ACTION_SCOPE_MAP`, `check_policy`, `revoke_token`,
`sign_revocation`, `publish_revocation`). Real projects match none of them and
fall through to a generic fallback that turned plain English words into
*mandatory* proof terms — guaranteeing a refusal.

The system was not broken. It was overfit.

## Verified state

Two projects used for validation:

| project | id | stack |
|---|---|---|
| flamingo | `70e27f06-5536-41d4-8bbe-cd6fb3a9e875` | React / Vite / TS |
| stardust | `1714646f-feba-4a47-af91-95d45241481d` | Python / FastAPI / Snowflake |

Repo-meta questions, both projects: `confidence 1.0`, `answerable True`, citing
`package.json` / `Dockerfile` / `README.md`. Nonsense control query correctly
rejected at `0.35`. 43 unit tests pass.

## What changed

1. **Voyage rerank had never actually run.** `RETRIEVAL_VOYAGE_RERANK_ENABLED`
   was false in the container. `docker restart` does **not** reload `env_file` —
   only `docker compose up -d` recreates with new env. Any `.env` toggle
   followed by `docker restart` is a no-op, so earlier true/false comparisons
   were invalid.
2. **Rerank score writeback.** `voyage_rerank()` returned an ordering and
   discarded `relevance_score`; `_reorder_by_keys` reordered without touching
   `score`; `diversify_hits` then re-sorted by the stale score, erasing the
   ranking entirely. Scores are now folded into `score`.
3. **Obligation gate.** Plain English words can no longer become mandatory
   proof (`looks_like_code_term`). A plan of only soft obligations reports
   `authoritative: False` and defers to the judge instead of forcing a refusal.
4. **Confidence reflects relevance.** Reranker relevance caps confidence, so an
   irrelevant pile of code can no longer score 1.0. Manifests are exempt —
   they are addressed by name, and a dependency list scores ~0.33 similarity to
   the question it definitively answers.
5. **Manifest routing.** `QueryService.fetch_manifests()` reads manifests by
   filename via chunks (not symbols — `package.json` has no code symbols).
   Triggered by `looks_like_repo_meta()`.
6. **Config:** `LLM_MAX_RPM` 15 → 60, `LLM_MAX_CONCURRENT` 2 → 6 (Prism was
   throttling itself and the judge silently returned `None`), model
   `gpt-4o-mini` → `gpt-4o`. Backup at `backend/.env.bak.*`.

## Recurring bug pattern — watch for this

The same defect appeared in **three** places: a value is computed, then dropped
at an allowlist boundary.

- `voyage_rerank()` parsed `relevance_score`, returned only indices
- `_format_symbol_hit()` allowlist dropped `rerank_score`
- `_compact_symbol()` allowlist dropped `rerank_score`

Any new per-hit field must be added to both formatters or it vanishes silently.

## Open work

- **Code queries are now the weakest path.** `how does the Instagram connector
  fetch hashtag data` → `conf 0.42, answerable False`, top hits `src/App.tsx`
  ×3, despite raw `QueryService.search` scoring it 0.586 and ranking the right
  file first. Something in the assembler loop degrades it relative to plain
  search. Pre-existing, not caused by the changes above. **Start here.**
- Chat (`/chat/conversations/{id}/messages`) and enhance-prompt
  (`/canvas/generate`) never driven end to end — both stream and need a
  conversation created first.
- MCP route never returns `answerability` (`app/api/routes/mcp.py`), so the
  injection path cannot tell whether evidence was judged sufficient.
- Delete `architecture_goldens` + `test_architecture_goldens.py` (decided).
  They cannot run locally anyway — `pytest` is installed neither on the host
  nor in the image.
- Pre-existing 500: `GET /api/v1/intelligence/projects/{id}/search` returns
  `evidence_json` as a JSON string where `SearchHit` expects a dict.

## Testing without pytest

`pytest` is unavailable on the host and in the image. Run test functions via an
import harness inside the container:

```bash
docker cp tests prism-backend-1:/tmp/tests
MSYS_NO_PATHCONV=1 docker exec prism-backend-1 python -c "
import sys, importlib; sys.path.insert(0,'/app'); sys.path.insert(0,'/tmp/tests')
m = importlib.import_module('test_obligations')
[getattr(m,n)() for n in dir(m) if n.startswith('test_')]"
```

Probe the real pipeline by constructing the assembler directly — no HTTP auth
needed, and it bypasses the extension's device-token requirement:

```python
init_intelligence_store(Path(settings.intelligence_db_path))
qs = QueryService(get_intelligence_repository())
asm = ContextAssembler(query_service=qs, memory_service=None, work_recall_factory=None)
```
