# PromptOS Backend — Feature Tracker

> **Purpose:** Track all production backend capabilities. No scaffold-only or “verify it works” items — every row is a real feature the product needs.  
> **Scope:** Backend only (`backend/`). Frontend and Bridge have separate trackers.  
> **Total:** 20 features × 5 sub-features = **100 trackable items**  
> **How to build:** Follow [CODING_STANDARDS.md](./CODING_STANDARDS.md) for file layout, SOLID, logging, and migrations.

---

## How to use this file

1. Mark sub-features `[x]` when shipped and wired into the real user flow.
2. A feature is **done** only when all 5 sub-features are complete.
3. Build in the suggested order (dependencies flow downward).
4. Do not check off infra-only stubs (e.g. empty `/health` with no behavior).

**Status key**

| Mark | Meaning |
|------|---------|
| `[ ]` | Not started |
| `[~]` | In progress (optional — replace with `[ ]` or `[x]`) |
| `[x]` | Done in production path |

---

## Build order overview

```text
Phase A — Identity & data
  F01 → F02 → F17

Phase B — Core pipeline (Copy Mode MVP)
  F03 → F04 → F05 → F06 → F07 → F08 → F09 → F10 → F11 → F12

Phase C — Codebase awareness
  F18 → F19 → F20

Phase D — Execute Mode & learning
  F13 → F14 → F15 → F16
```

---

## F01 — Authentication & API Security

**Goal:** Every API call is tied to a user. Keys are hashed; routes are protected.

| ID | Sub-feature | Delivers |
|----|-------------|----------|
| F01.1 | `[x]` **User registration & persistence** — `users` table, create user with email, UUID primary key | Users exist in Postgres |
| F01.2 | `[ ]` **API key generation & bcrypt hashing** — issue key once, store `api_key_hash` only | Secure credential model |
| F01.3 | `[ ]` **Auth dependency middleware** — validate `Authorization: Bearer <key>` on protected routes, attach `user_id` to request | All business routes secured |
| F01.4 | `[ ]` **User-scoped resource isolation** — tasks, projects, runs filtered by authenticated user | No cross-user data leak |
| F01.5 | `[ ]` **Rate limiting per API key** — slowapi or Redis counter on task/create and LLM-heavy routes | Abuse & cost protection |

**Depends on:** Postgres  
**Blocks:** F02, F03, F17

---

## F02 — User Preferences & Onboarding Policy

**Goal:** Persist per-user style and apply conservative defaults for new users.

| ID | Sub-feature | Delivers |
|----|-------------|----------|
| F02.1 | `[ ]` **Preferences schema & CRUD** — `user_preferences` table + GET/PATCH `/api/v1/users/me/preferences` | Stored output_style, expertise_level, preferred_model, domain_tags, constraints |
| F02.2 | `[ ]` **Default policy on first login** — auto-create preferences: `companion` mode, minimal change budget, step approval | Safe defaults without user config |
| F02.3 | `[ ]` **Onboarding answers → preference mapping** — map task type / existing code / carefulness to `ScopePolicy` inputs | Wizard choices affect backend behavior |
| F02.4 | `[ ]` **Preference injection into pipeline** — preferences loaded in Context Assembler Layer 3 on every run | Optimizer & Scope Guard see user prefs |
| F02.5 | `[ ]` **Preference learning from feedback** — update domain_tags, constraints, output_style when patterns detected in F15 | System adapts per user over time |

**Depends on:** F01  
**Blocks:** F06, F07, F10

---

## F03 — Task & Run Management API

**Goal:** HTTP API for creating tasks, clarifying intent, and managing prompt runs.

| ID | Sub-feature | Delivers |
|----|-------------|----------|
| F03.1 | `[x]` **Create task** — `POST /api/v1/tasks` with `raw_input`, optional `project_id`, persists `tasks` row | Entry point for user requests |
| F03.2 | `[ ]` **Clarify missing info** — `POST /api/v1/tasks/{id}/clarify` merges answers, resumes pipeline | Handles Intent Parser pause |
| F03.3 | `[ ]` **Task status & intent retrieval** — `GET /api/v1/tasks/{id}` returns status + `ParsedIntent` JSON | Frontend polls task state |
| F03.4 | `[ ]` **Prompt run records** — create `prompt_runs` linked to task, store `graph_json`, `scope_policy_json`, `approval_mode` | Durable run history |
| F03.5 | `[ ]` **Run & node queries** — `GET /api/v1/runs/{id}`, `GET /api/v1/runs/{id}/nodes` with full node prompts and status | UI renders plan and results |

**Depends on:** F01, F04 (for full flow)  
**Blocks:** F11, F12

---

## F04 — Pipeline Orchestrator

**Goal:** Coordinate the 10-stage pipeline from task creation to completion.

| ID | Sub-feature | Delivers |
|----|-------------|----------|
| F04.1 | `[ ]` **Pipeline state machine** — statuses: `created → parsing → clarifying → scoping → planning → optimizing → awaiting_approval → executing → completed / failed` | Predictable lifecycle |
| F04.2 | `[ ]` **Stage sequencing service** — invoke F05→F06→F07→F08→F09→F10 in order with error boundaries | Single orchestration entry |
| F04.3 | `[ ]` **RunContext bootstrap** — create `run_id`, `session_id`, wire user + project + env on pipeline start | Shared context for all engines |
| F04.4 | `[ ]` **Clarification gate** — stop pipeline when `missing_info` non-empty; resume on F03.2 | No silent guesses |
| F04.5 | `[ ]` **Approval & execution handoff** — after F11 approval, route to F12 (copy) or F13 (execute) based on `ScopePolicy.output_format` | Correct output path |

**Depends on:** F03, F05–F11  
**Blocks:** End-to-end product flow

---

## F05 — Intent Parser Engine

**Goal:** Convert raw user input into structured `ParsedIntent` via LLM.

| ID | Sub-feature | Delivers |
|----|-------------|----------|
| F05.1 | `[ ]` **ParsedIntent Pydantic schema** — goal, complexity, domain, task_type, missing_info, sub_goals, suggested_model, requires_codebase | Contract for downstream engines |
| F05.2 | `[ ]` **LiteLLM structured extraction** — system prompt + JSON/schema mode, parse into `ParsedIntent` | Real intent parsing |
| F05.3 | `[ ]` **Session context in parse** — include Layer 2 recent turns so “make it shorter” resolves | Multi-turn understanding |
| F05.4 | `[ ]` **Complexity & task_type classification** — drive graph size and Scope Guard mode selection | Right-sized plans |
| F05.5 | `[ ]` **Persist intent on task** — save `intent_json` on `tasks`, set task status | Auditable parsed intent |

**Depends on:** F14, F07 (session)  
**Blocks:** F06, F08

---

## F06 — Scope Guard Engine

**Goal:** Enforce change budgets and prevent over-architecting existing codebases.

| ID | Sub-feature | Delivers |
|----|-------------|----------|
| F06.1 | `[ ]` **ScopePolicy & ChangeBudget models** — mode, max_files, max_new_files, refactor_level, architecture_changes, max_prompts, output_format | Typed safety contract |
| F06.2 | `[ ]` **Mode selection rules** — companion / indexed / greenfield from task_type + project connection + onboarding | Automatic mode pick |
| F06.3 | `[ ]` **Change budget defaults** — new user + existing code → max 3 files, no refactor, architecture locked | Token & refactor protection |
| F06.4 | `[ ]` **User override support** — accept explicit “allow broader changes” from preferences or task metadata | Power users not blocked |
| F06.5 | `[ ]` **Persist scope on run** — store `scope_policy_json` on `prompt_runs` for audit and export | Reproducible constraints |

**Depends on:** F02, F05, F17  
**Blocks:** F08, F10, F12

---

## F07 — Context Assembler

**Goal:** Merge all 5 context layers + codebase into `RunContext` before graph build and optimization.

| ID | Sub-feature | Delivers |
|----|-------------|----------|
| F07.1 | `[ ]` **RunContext model** — identity, intra-run, session, prefs, memory, env, project, scope | Single context object |
| F07.2 | `[ ]` **Layer 1 intra-run state** — Redis `run:{id}:state` for `node_outputs`, updated as nodes complete | DAG nodes see upstream output |
| F07.3 | `[ ]` **Layer 2 session store** — Redis `session:{id}`, 30 min TTL, append turns on task create/complete | Short-term conversation memory |
| F07.4 | `[ ]` **Layer 5 environment assembly** — fresh `available_models`, `current_datetime`, `available_mcp_tools`, workspace name | Per-request env context |
| F07.5 | `[ ]` **Codebase slice attachment** — attach `ProjectProfile` + `relevant_files` from F19 when `requires_codebase` or project connected | Indexer feeds pipeline |

**Depends on:** F02, F16, F17, F19  
**Blocks:** F08, F09, F10

---

## F08 — Graph Builder Engine

**Goal:** Build LangGraph DAG of `PromptNode`s with correct dependencies and node types.

| ID | Sub-feature | Delivers |
|----|-------------|----------|
| F08.1 | `[ ]` **PromptNode schema** — id, name, template, dependencies, model, target_files, tools, node_type, limits | Node contract |
| F08.2 | `[ ]` **Mode-specific graph templates** — companion: inspect→implement→verify; indexed: parallel file nodes; greenfield: full stack | Correct graph shape per mode |
| F08.3 | `[ ]` **Sub-goal → node decomposition** — map `ParsedIntent.sub_goals` to nodes with dependency edges | Task breakdown |
| F08.4 | `[ ]` **Target file binding** — assign `target_files` from F19 retriever to implement nodes | File-scoped prompts |
| F08.5 | `[ ]` **Persist graph & prompt_nodes rows** — save `graph_json` on run, insert `prompt_nodes` with exec_order | Durable executable plan |

**Depends on:** F05, F06, F07, F19  
**Blocks:** F09, F10, F13

---

## F09 — Context Selector

**Goal:** Trim RunContext to per-node token budget before optimization/execution.

| ID | Sub-feature | Delivers |
|----|-------------|----------|
| F09.1 | `[ ]` **Per-node token budget config** — default ~4K, configurable by node_type | Prevents context overflow |
| F09.2 | `[ ]` **Long output summarization** — compress node outputs >500 tokens via cheap LLM (F14) | Fits prior node results |
| F09.3 | `[ ]` **File relevance ranking** — score `relevant_files` for current node; keep top N | Only needed files in prompt |
| F09.4 | `[ ]` **Mandatory context preservation** — always include original_input, scope_policy, user prefs | Safety constraints never dropped |
| F09.5 | `[ ]` **Selector output contract** — return trimmed dict consumed by F10 and F13 | Stable interface between engines |

**Depends on:** F07, F08, F14  
**Blocks:** F10, F13

---

## F10 — Prompt Optimizer

**Goal:** Transform raw templates into production-quality, constraint-rich prompts.

| ID | Sub-feature | Delivers |
|----|-------------|----------|
| F10.1 | `[ ]` **Constraint injection** — append Scope Guard rules: max files, no refactor, follow existing patterns | Safe Cursor prompts |
| F10.2 | `[ ]` **Role & domain persona** — select system persona from domain + user expertise_level | Better LLM behavior |
| F10.3 | `[ ]` **Target file & verification blocks** — “Inspect first”, file list, self-check steps in output | Structured prompt sections |
| F10.4 | `[ ]` **Few-shot retrieval hook** — pull top 3 MemoryEntry from F16 (score > 0.8) into optimizer context | Learning-powered optimization |
| F10.5 | `[ ]` **Write optimized_prompt on prompt_nodes** — persist final text, ready for approval and export | Stored optimized artifacts |

**Depends on:** F06, F09, F16  
**Blocks:** F11, F12

---

## F11 — Approval Gate

**Goal:** User control before prompts leave the system or execute.

| ID | Sub-feature | Delivers |
|----|-------------|----------|
| F11.1 | `[ ]` **Approval modes** — `auto`, `step`, `full`; stored on `prompt_runs.approval_mode` | User-chosen control level |
| F11.2 | `[ ]` **Step pause logic** — halt pipeline before each node in `step` mode; `full` pauses once before all | Gated progression |
| F11.3 | `[ ]` **Approve endpoint** — `POST /api/v1/runs/{id}/approve` with node_id or full-plan flag | Resume pipeline |
| F11.4 | `[ ]` **Inline prompt edit** — `PATCH /api/v1/runs/{id}/nodes/{nid}` updates `optimized_prompt` before approve | User corrections |
| F11.5 | `[ ]` **Redis pub/sub + WebSocket events** — publish `approval.required`; stream via `WS /runs/{id}/stream` | Real-time UI blocking |

**Depends on:** F03, F10  
**Blocks:** F04 handoff, F12, F13

---

## F12 — Output Router & Cursor Export

**Goal:** Deliver Copy Mode prompt bundles formatted for Cursor/Claude.

| ID | Sub-feature | Delivers |
|----|-------------|----------|
| F12.1 | `[ ]` **Output mode routing** — if `cursor_scoped` → copy path; if `full_execution` → F13 | Correct delivery channel |
| F12.2 | `[ ]` **Cursor bundle builder** — ordered prompts with headers: Goal, Inspect, Constraints, Steps | Paste-ready format |
| F12.3 | `[ ]` **Export endpoint** — `GET /api/v1/runs/{id}/export` returns JSON + plain text bundle | Frontend copy button |
| F12.4 | `[ ]` **Node-type ordering** — inspect → implement → verify sequence in export | Correct user workflow |
| F12.5 | `[ ]` **Scope policy appendix** — attach change budget summary to export so user sees limits | Transparency |

**Depends on:** F06, F10, F11  
**Blocks:** Copy Mode MVP completion

---

## F13 — Execution Engine (Celery + DAG)

**Goal:** Execute approved prompt nodes in dependency order with parallelism.

| ID | Sub-feature | Delivers |
|----|-------------|----------|
| F13.1 | `[ ]` **Celery app & worker service** — broker Redis, task definitions, worker container | Async execution |
| F13.2 | `[ ]` **DAG dependency resolver** — schedule nodes when all dependencies completed | Correct execution order |
| F13.3 | `[ ]` **Parallel fan-out** — independent nodes dispatched concurrently | Faster multi-node runs |
| F13.4 | `[ ]` **Retry & timeout policy** — max 2 retries, 120s node timeout, mark node failed | Resilient execution |
| F13.5 | `[ ]` **Progress streaming** — emit `node.started`, `node.completed`, `node.failed` on WebSocket; update `prompt_nodes.status` | Live run visibility |

**Depends on:** F08, F09, F11, F14  
**Blocks:** F15, Execute Mode

---

## F14 — LLM Gateway (LiteLLM)

**Goal:** Single model-agnostic interface for all LLM calls across engines.

| ID | Sub-feature | Delivers |
|----|-------------|----------|
| F14.1 | `[ ]` **LiteLLM client wrapper** — unified `complete()` / `acomplete()` with model string | One integration point |
| F14.2 | `[ ]` **Provider config from env** — OpenAI, Anthropic, Ollama, Groq via env vars | Swappable providers |
| F14.3 | `[ ]` **Model routing by role** — parser model, optimizer model, judge model, summarizer model | Cost vs quality balance |
| F14.4 | `[ ]` **Token & latency capture** — return usage metadata stored on `prompt_nodes.tokens_used` | Cost tracking |
| F14.5 | `[ ]` **Langfuse trace integration** — trace every call with run_id, node_id, model, tokens | Observability |

**Depends on:** Redis (optional for caching later)  
**Blocks:** F05, F09, F10, F13, F15

---

## F15 — Result Processor & Quality Judge

**Goal:** Score outputs, persist results, trigger preference updates.

| ID | Sub-feature | Delivers |
|----|-------------|----------|
| F15.1 | `[ ]` **Store result_text on prompt_nodes** — persist LLM output per node after execution | Durable results |
| F15.2 | `[ ]` **LLM-as-judge quality score** — 0.0–1.0 score via cheap model comparing output to intent | Automated quality signal |
| F15.3 | `[ ]` **Run completion aggregation** — roll up node statuses, set `prompt_runs.status = completed` | Finished run state |
| F15.4 | `[ ]` **Feedback endpoint** — `POST /api/v1/feedback` with rating, edit, was_accepted | User signal collection |
| F15.5 | `[ ]` **Post-feedback hooks** — invoke F16 memory write + F02 preference update on feedback | Closes learning loop |

**Depends on:** F13, F14  
**Blocks:** F16

---

## F16 — Memory Engine

**Goal:** Embed successful prompts, retrieve few-shot examples for future optimization.

| ID | Sub-feature | Delivers |
|----|-------------|----------|
| F16.1 | `[ ]` **Qdrant `prompt_memory` collection** — vector size aligned with embedding model | Vector storage ready |
| F16.2 | `[ ]` **MemoryEntry embed & upsert** — on run complete, embed prompt+context+result summary | Stored learning artifacts |
| F16.3 | `[ ]` **Semantic retrieval API** — query by current intent embedding, filter `quality_score > 0.8`, top 3 | Few-shot source |
| F16.4 | `[ ]` **Accepted vs rejected weighting** — boost accepted, store rejection patterns as negative constraints | Quality-aware memory |
| F16.5 | `[ ]` **Memory search debug endpoint** — `GET /api/v1/memory/search?q=...` for internal inspection | Operability |

**Depends on:** F14, F15, Qdrant  
**Blocks:** F10 few-shot loop

---

## F17 — Project Registry & Connection

**Goal:** Connect user repos to PromptOS (manual path or bridge path).

| ID | Sub-feature | Delivers |
|----|-------------|----------|
| F17.1 | `[ ]` **Connect project endpoint** — `POST /api/v1/projects` with name + root_path, validate path exists/mounted | Manual folder connect |
| F17.2 | `[ ]` **Project profile storage** — `projects` row with source (`manual` \| `bridge`), index_status | Registry of connected repos |
| F17.3 | `[ ]` **List & get project** — `GET /api/v1/projects/{id}` returns stack_json, index_status, last_synced_at | UI project status |
| F17.4 | `[ ]` **User-project ownership** — projects scoped to authenticated user | Isolation |
| F17.5 | `[ ]` **Reindex trigger** — `POST /api/v1/projects/{id}/reindex` enqueues F18 index job | Force refresh |

**Depends on:** F01  
**Blocks:** F18, F06 indexed mode, F07

---

## F18 — Codebase Indexer

**Goal:** Build and maintain ProjectProfile via fast, deep, and incremental scans.

| ID | Sub-feature | Delivers |
|----|-------------|----------|
| F18.1 | `[ ]` **Fast scan job** — repo tree respecting .gitignore, detect configs (package.json, pyproject.toml, etc.) | 2–5s initial profile |
| F18.2 | `[ ]` **Stack inference** — language, framework, database from configs and file extensions | `stack_json` on project |
| F18.3 | `[ ]` **Domain tagging** — label paths/domains: auth, api, db, frontend | Domain-aware retrieval |
| F18.4 | `[ ]` **Deep scan job** — tree-sitter symbols, file summaries, `project_files` rows | Rich file index |
| F18.5 | `[ ]` **Incremental re-index** — on file change (F20), re-hash and update only changed paths | Efficient sync |

**Depends on:** F17, Celery, Qdrant (for embeddings in deep scan)  
**Blocks:** F19

---

## F19 — Relevant File Retriever

**Goal:** Return the right files for a task to feed Graph Builder and Optimizer.

| ID | Sub-feature | Delivers |
|----|-------------|----------|
| F19.1 | `[ ]` **Keyword & path matching** — match intent keywords to paths and domain tags | Baseline retrieval |
| F19.2 | `[ ]` **Symbol search** — find files by function/class names related to intent | Precision for code tasks |
| F19.3 | `[ ]` **Embedding similarity search** — Qdrant `project_files` collection, top-K chunks | Semantic retrieval |
| F19.4 | `[ ]` **Recency boost from bridge** — rank up recently opened/edited files from F20 events | Active file awareness |
| F19.5 | `[ ]` **FileSummary response contract** — path, language, summary, relevance_score for RunContext | Stable retriever output |

**Depends on:** F18, F20  
**Blocks:** F07, F08

---

## F20 — Bridge Sync & Event Ingestion

**Goal:** Ingest Cursor Bridge events and keep project index fresh.

| ID | Sub-feature | Delivers |
|----|-------------|----------|
| F20.1 | `[ ]` **Event ingestion endpoint** — `POST /api/v1/bridge/events` with typed payload validation | Bridge → API channel |
| F20.2 | `[ ]` **workspace_opened handler** — create/update project, set root_path, enqueue F18 full index | Auto-connect from Cursor |
| F20.3 | `[ ]` **file_changed / file_opened handlers** — log `project_events`, enqueue incremental F18 | Live sync |
| F20.4 | `[ ]` **git_commit & selection_shared handlers** — update recent_changes; inject selection into session/context | Richer context |
| F20.5 | `[ ]` **Bridge health endpoint** — `GET /api/v1/bridge/status` last seen, connected project_id | UI connection indicator |

**Depends on:** F17, F18  
**Blocks:** F19 recency boost, hybrid 2+3 flow

---

## Progress summary

| Feature | Name | Done | Sub-features |
|---------|------|------|--------------|
| F01 | Authentication & API Security | 1/5 | ⬜⬜⬜⬜⬜ |
| F02 | User Preferences & Onboarding Policy | 0/5 | ⬜⬜⬜⬜⬜ |
| F03 | Task & Run Management API | 0/5 | ⬜⬜⬜⬜⬜ |
| F04 | Pipeline Orchestrator | 0/5 | ⬜⬜⬜⬜⬜ |
| F05 | Intent Parser Engine | 0/5 | ⬜⬜⬜⬜⬜ |
| F06 | Scope Guard Engine | 0/5 | ⬜⬜⬜⬜⬜ |
| F07 | Context Assembler | 0/5 | ⬜⬜⬜⬜⬜ |
| F08 | Graph Builder Engine | 0/5 | ⬜⬜⬜⬜⬜ |
| F09 | Context Selector | 0/5 | ⬜⬜⬜⬜⬜ |
| F10 | Prompt Optimizer | 0/5 | ⬜⬜⬜⬜⬜ |
| F11 | Approval Gate | 0/5 | ⬜⬜⬜⬜⬜ |
| F12 | Output Router & Cursor Export | 0/5 | ⬜⬜⬜⬜⬜ |
| F13 | Execution Engine | 0/5 | ⬜⬜⬜⬜⬜ |
| F14 | LLM Gateway | 0/5 | ⬜⬜⬜⬜⬜ |
| F15 | Result Processor & Quality Judge | 0/5 | ⬜⬜⬜⬜⬜ |
| F16 | Memory Engine | 0/5 | ⬜⬜⬜⬜⬜ |
| F17 | Project Registry & Connection | 0/5 | ⬜⬜⬜⬜⬜ |
| F18 | Codebase Indexer | 0/5 | ⬜⬜⬜⬜⬜ |
| F19 | Relevant File Retriever | 0/5 | ⬜⬜⬜⬜⬜ |
| F20 | Bridge Sync & Event Ingestion | 0/5 | ⬜⬜⬜⬜⬜ |
| **TOTAL** | | **1/100** | |

---

## MVP cut lines

Use these to ship incrementally without fake features.

### MVP 1 — Copy Mode without codebase (ship first)

Complete: **F01, F02, F03, F04, F05, F06, F07 (layers 1–3,5 only), F08, F09, F10, F11, F12, F14**

User can: submit task → get scoped Cursor prompts → approve/edit → copy export.

### MVP 2 — Codebase-aware Copy Mode

Add: **F17, F18 (fast scan only), F19, F07.5**

User can: connect folder → prompts target real files.

### MVP 3 — Execute Mode + learning

Add: **F13, F15, F16, F18 (deep scan), F07 layers 4**

User can: run prompts inside PromptOS; system learns from feedback.

### MVP 4 — Cursor Bridge hybrid

Add: **F20, F18.5, F19.4**

User can: auto-sync workspace from Cursor without manual folder pick.

---

## Feature → architecture doc mapping

| Feature | ARCHITECTURE.md section |
|---------|-------------------------|
| F05 | §8.1 Intent Parser |
| F06 | §8.2 Scope Guard |
| F07 | §8.4, §9 Context |
| F08 | §8.3 Graph Builder |
| F09 | §8.5 Context Selector |
| F10 | §8.6 Optimizer |
| F11 | §8.7 Approval Gate |
| F12 | §8.8 Output Router |
| F13 | §8.9 Execution Engine |
| F14 | §8.9 + §13 LiteLLM |
| F15 | §8.10 Result Processor |
| F16 | §8.11 Memory Engine |
| F17–F20 | §10 Codebase Awareness |
| F03 | §16 API Reference |

---

## Explicitly excluded (not tracked here)

These are not separate features because they are not product capabilities:

- Empty health-check-only endpoints
- Placeholder CRUD with hardcoded JSON
- “Hello world” Celery task
- Test fixtures and mock LLM stubs as deliverables
- Docker compose without wired business logic
- Frontend components (separate tracker)

Database migrations are **part of** the feature that owns the table (e.g. F01 owns `users`, F03 owns `tasks`).

---

*Update checkboxes in this file as you ship. When a sub-feature is done, change `[ ]` to `[x]` and refresh the progress summary table.*
