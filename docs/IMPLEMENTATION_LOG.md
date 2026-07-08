# Prism — Implementation Log

> **A living document.** Every time meaningful work is committed to this repo, this file gets updated with what changed, why it matters, and how it affects the app — in plain English.

**Last updated:** 2026-07-09 · **Latest commit:** indexing docs, tests, and remote incremental status fix

---

## How to read this document

| Section | What it is |
|---------|------------|
| [Quick status](#quick-status) | One-screen summary of what works today |
| [Glossary](#glossary-plain-english) | Every Prism-specific term explained simply |
| [Implementation timeline](#implementation-timeline) | Chronological log tied to git commits |
| [Feature deep-dives](#feature-deep-dives) | Detailed “what / why / how / user impact” per area |
| [What’s next](#whats-next) | Not built yet — so you know the boundaries |

**Audience:** You don’t need to read code to understand what Prism can do after reading this.

---

## How to maintain this file

When you commit a feature, bug fix, or meaningful refactor:

1. Add a row to the [Implementation timeline](#implementation-timeline) with the commit hash and one-line summary.
2. Add or update a section under [Feature deep-dives](#feature-deep-dives) with:
   - **What** was built
   - **Why** (problem it solves)
   - **How** (high-level, no jargon)
   - **User impact** (what someone using the app will notice)
   - **App behaviour** (what the backend actually does differently)
3. If you introduce a new term, add it to the [Glossary](#glossary-plain-english).
4. Update **Last updated** and **Latest commit** at the top.
5. If something was removed or changed, strike through or mark **Updated** with the new behaviour — don’t delete history; add a note.

---

## Quick status

| Area | Status | You can… |
|------|--------|----------|
| Sign up / log in | ✅ Done | Create account, log in, stay signed in with refresh tokens |
| API keys | ✅ Done | Issue a long-lived API key for scripts/automation |
| User preferences | ✅ Done | GET/PATCH your style, constraints, and scope settings |
| Onboarding wizard (API) | ✅ Done | POST answers → backend sets your default “how careful should AI be?” policy |
| Preference governance | ✅ Done | Presets, project overrides, audit log, policy preview, learning controls |
| Create task | ✅ Done | POST a raw request (`raw_input`) to start a task; optionally link a project |
| Clarify task | ✅ Done | Answer missing-info questions on a paused task; pipeline resume signal when done |
| Get task status | ✅ Done | Poll task status and typed `parsed_intent` by id |
| Create prompt run | ✅ Done | Start a run for a task with scope policy + preference snapshot |
| Get run & nodes | ✅ Done | Poll run status/graph and list node prompts + execution status |
| List runs for task | ✅ Done | GET all runs for a task (newest first) for retry/history UI |
| Task pipeline (export) | ⬜ Partial | Run query works; export endpoint not yet |
| Codebase indexing (fast scan) | ✅ Done | Connect project or open in Cursor → files, symbols, import graph indexed |
| Codebase indexing (deep / embeddings) | ⬜ Partial | Runs when `GOOGLE_API_KEY` set; optional Qdrant vectors |
| Relevant file retrieval | ✅ Done | `POST /registry/projects/{id}/relevant-files` hybrid keyword + semantic + graph |
| Bridge remote indexing | ✅ Done | Cross-device/ngrok: Bridge scans locally, pushes batches to API |
| Frontend index status UI | ✅ Done | Dashboard + projects show live `indexing_fast` / `ready_fast` states |
| Frontend settings UI | ⬜ Partial | Login/signup/dashboard exist; preference screens not wired yet |

**Tests:** 200+ backend tests (unit + API); indexer module tests in `tests/test_scanner.py`, `tests/test_indexer_service.py`, etc. Run with `./scripts/test.sh` or see [CODEBASE_INDEXING.md](./CODEBASE_INDEXING.md#testing).

---

## Glossary (plain English)

These are Prism-specific words you’ll see in code, API responses, and this doc.

### Change budget

**What it means:** A set of limits on how much the AI is allowed to change in your codebase in one run.

Think of it like a spending limit on edits:

| Field | Plain meaning |
|-------|---------------|
| `max_files_to_edit` | “Touch at most this many existing files.” |
| `max_new_files` | “Create at most this many new files.” |
| `refactor_level` | `none` = no restructuring, `light` = small cleanups OK, `full` = bigger refactors allowed |
| `must_follow_existing` | “Match the patterns already in the repo.” |
| `architecture_changes` | “Are big structural changes (new layers, moving modules) allowed?” |

**Why it exists:** Without a budget, AI tools often rewrite half the project for a one-line bug fix. The budget keeps changes small and predictable.

**User perspective:** After onboarding as a “fix a bug” person, your budget is tight (e.g. 2 files max). After choosing “greenfield new app,” it’s much looser.

---

### Scope mode

**What it means:** How aggressively Prism uses your codebase when planning prompts.

| Mode | Plain meaning |
|------|---------------|
| `companion` | Light touch — small, safe changes; good for quick fixes |
| `indexed` | Uses your indexed project files to target the right places |
| `greenfield` | Building from scratch — full execution style, larger changes OK |

**User perspective:** This is the difference between “help me patch auth” vs “help me build a new service from zero.”

---

### Scope policy

**What it means:** The full rule set for a run: scope mode + change budget + how many prompt steps (`max_prompts`) + output format (Cursor-scoped vs full execution).

**User perspective:** You don’t set this manually every time — onboarding and preferences fill it in. `GET /users/me/policy-preview` shows what the backend *would* use before you start a task.

---

### Output style

**What it means:** How verbose AI responses should be.

| Value | Plain meaning |
|-------|---------------|
| `concise` | Short, to the point |
| `balanced` | Default middle ground |
| `detailed` | More explanation |
| `step-by-step` | Walk through steps explicitly |

**User perspective:** If you often say “too long,” learning can nudge this toward `concise`.

---

### Expertise level

**What it means:** How much hand-holding the prompts assume.

| Value | Plain meaning |
|-------|---------------|
| `beginner` | More explanation, simpler terms |
| `intermediate` | Default |
| `senior` | Less basics, more density |

---

### Approval mode

**What it means:** How much human confirmation is required before executing prompt steps.

| Value | Plain meaning |
|-------|---------------|
| `auto` | Run without stopping |
| `step` | Pause before each major step (default) |
| `full` | Review everything before anything runs |

---

### Domain tags

**What it means:** Short labels like `python`, `react`, `testing` that tell the optimizer what stack/context you care about.

**Manual vs learned:** You can set tags yourself. The system can also **learn** tags from your feedback (e.g. you keep mentioning FastAPI → tag `python` gets learned).

---

### Constraints

**What it means:** Free-text rules you want every prompt to respect, e.g. “Always add type hints” or “Prefer minimal diffs.”

**Manual vs learned:** Same split as domain tags — your explicit rules vs patterns inferred from thumbs-down feedback.

---

### Layer 3 (context layer)

**What it means:** In Prism’s pipeline, user preferences are loaded as **Layer 3** of the run context — permanent user policy that every engine sees (optimizer, scope guard, etc.).

**User perspective:** You set preferences once; every future task inherits them unless a project override says otherwise.

---

### Effective preferences

**What it means:** The *actual* settings used for a run after merging:

```
Your manual preferences
+ learned preferences (if any)
+ project-specific overrides (if any)
= effective preferences
```

**User perspective:** Project settings win for things they specify; everything else comes from your global profile.

---

### Preference preset

**What it means:** A named bundle of settings you can apply in one click (via API today).

| Preset | Intended use |
|--------|----------------|
| `minimal-fix` | Smallest possible change — bug fixes |
| `feature-work` | Balanced — add a feature to existing code |
| `greenfield-build` | New project — larger budget, full approval |

---

### Preference audit log

**What it means:** A history of who/what changed your preferences — manual edits, onboarding, presets, learning, project overrides, resets.

**User perspective:** “Why did my style switch to concise?” → check `GET /users/me/preferences/audit`.

---

### Auto-learn preferences

**What it means:** Opt-in switch (`auto_learn_preferences`). When **off** (default), feedback does not change your profile. When **on**, repeated patterns in ratings/edits can update **learned** fields only.

**User perspective:** You stay in control — learning never runs unless you enable it.

---

### Learning rate limit

**What it means:** At most one learning update per 60 seconds per user, so a burst of feedback doesn’t thrash your settings.

---

### Run snapshot (`user_preferences_json`)

**What it means:** When a prompt run starts, the backend saves a frozen copy of effective preferences on that run row. Later you can see exactly what policy was active for that run — even if you changed settings since.

**User perspective:** Debugging “why did that run behave differently?” — the snapshot is the answer.

---

### Change budget version

**What it means:** A schema version number on stored budgets. If we add new budget fields in the future, old rows get merged with safe defaults instead of breaking.

---

### Task

**What it means:** A single user request — your original idea in plain English (`raw_input`) — stored permanently with a unique id. Everything else (parsing, planning, runs) hangs off the task.

**User perspective:** “Add OAuth login” is one task. You submit it once; Prism tracks it through parsing, planning, and export.

---

### Parsed intent

**What it means:** The structured breakdown of your request after the Intent Parser runs — goal, complexity, task type, sub-goals, and any **missing info** questions the system needs answered before continuing.

**User perspective:** You said “add login.” Parsed intent might record goal “Add OAuth login,” complexity 3, and ask “Which auth provider?”

---

### Prompt run

**What it means:** One execution attempt for a task — stores the scope policy, approval mode, execution graph, and preference snapshot used for that attempt. A task can have multiple runs (retries, revisions).

**User perspective:** You submit a task once, then each time Prism plans and executes prompts for it, that's a "run" you can track and approve.

---

### Clarification (missing info)

**What it means:** When the parser isn’t sure about something, it pauses the task in `clarifying` status and stores questions in `missing_info`. You answer via `POST /tasks/{id}/clarify`; answers merge into `clarifications` and drop off the pending list.

**User perspective:** Prism asks “Which auth provider?” — you reply “Auth0” — it remembers that and continues when all questions are answered.

---

### Onboarding completion

**What it means:** `onboarding_completed_at` timestamp + `onboarding_skipped` flag. Tracks whether you finished the wizard or hit “skip.”

---

## Implementation timeline

Chronological record of shipped work (newest last within each phase).

### Foundation

| Commit | Date | Summary |
|--------|------|---------|
| `5c7cfb8` | — | Repo init, README, gitignore |
| `7172803` | — | Full system architecture spec |
| `e12cab7` | — | Backend feature tracker (100 items) |
| `75f8c24` | — | Docker Compose stack (Postgres, Redis, Qdrant, backend, frontend) |
| `763914c` | — | FastAPI backend scaffold |
| `2f34e65` | — | Next.js frontend scaffold |
| `e8b7607` | — | Database models + initial migration |
| `a8f70bd` | — | Logging, error handling, app wiring |

### F01 — Authentication & security

| Commit | Summary |
|--------|---------|
| `d0756b8` | User registration with email persistence |
| `953ae8d` | API key generation (bcrypt hashed, shown once) |
| `48cd178` | Bearer auth middleware on protected routes |
| `b7bbb4f` | User-scoped resources — users only see their own data |
| `87cc188` | Redis sliding-window rate limiting |
| `3f8e444`–`709e015` | Password login, JWT access tokens, Redis sessions, refresh/logout |
| `b5ba117` | Auth + session test coverage |

### Frontend — auth & marketing

| Commit | Summary |
|--------|---------|
| `28e41cf`–`99b0ee0` | Tailwind, design system, landing page |
| `0fe2793` | Signup, login, session refresh, dashboard shell |

### F02 — User preferences & onboarding

| Commit | Summary |
|--------|---------|
| `f6977e4` | **F02.1** — Preferences GET/PATCH API |
| `58b83ad` | **F02.2** — Auto-create safe defaults on register/login |
| `2d20b7b` | **F02.3** — Onboarding answers → scope policy mapping |
| `4505a3b` | **F02.4** — Preferences injected into run context (Layer 3) |
| `80f7295` | **F02.5** — Learn preferences from feedback patterns |
| `680a133` | **F02.6** — Governance: learned/manual split, presets, audit, project overrides, snapshots |

### F03 — Task & run management

| Commit | Summary |
|--------|---------|
| `9cc9ef0` | **F03.1** — `POST /api/v1/tasks` create task with `raw_input`, optional `project_id` |
| `51fc54b` | **F03.2** — `POST /api/v1/tasks/{id}/clarify` merge answers into intent, resume pipeline |
| `8b19faa` | **F03.3** — `GET /api/v1/tasks/{id}` task status + typed ParsedIntent |
| `96f4978` | **F03.4** — `POST /api/v1/tasks/{id}/runs` create prompt run with scope policy |
| `043c33c` | **F03.5** — `GET /api/v1/runs/{id}`, `GET /api/v1/runs/{id}/nodes` run status + node queries |
| `574c870` | **F03.6** — `GET /api/v1/tasks/{id}/runs` list run history for a task |

---

## Feature deep-dives

---

### F01 — Authentication & API security

**Commits:** `d0756b8` through `87cc188`, plus session work `3f8e444`–`709e015`

#### What we built

- Users table with UUID ids and email
- Register and login with password (bcrypt)
- Short-lived **access tokens** (JWT) + **refresh tokens** stored in Redis
- Logout and session invalidation
- Optional **API keys** (`prism_sk_…`) for automation — hashed at rest, never stored plain
- Middleware that rejects unauthenticated requests on protected routes
- **Rate limits** on register, auth reads, auth writes (Redis sliding window)
- Every query scoped to the logged-in user — no cross-user access

#### Why

Prism handles prompts about *your* codebase and *your* preferences. We need identity first, and we need to prevent abuse (rate limits) and credential leaks (hashed keys, no plaintext passwords).

#### How (simple)

1. You register → password hashed → user row created.
2. Login → Redis session created → JWT returned.
3. Every API call sends `Authorization: Bearer <token>`.
4. Backend validates token/session, attaches `user_id`, filters all data by that id.

#### User impact

- You can sign up, log in, stay logged in, and log out safely.
- Your tasks, projects, and preferences will only ever belong to you.
- Too many failed attempts or spam registrations get throttled.

#### App behaviour

- Unauthenticated calls to `/users/me/*` → `401 Unauthorized`
- Inactive accounts → `403 Forbidden`
- API key and JWT both work as Bearer tokens

#### Key endpoints

| Method | Path | Purpose |
|--------|------|---------|
| POST | `/api/v1/auth/register` | Create account |
| POST | `/api/v1/auth/login` | Get tokens |
| POST | `/api/v1/auth/refresh` | Rotate tokens |
| POST | `/api/v1/auth/logout` | End session |
| GET | `/api/v1/auth/session` | Session metadata |
| POST | `/api/v1/users/{id}/api-key` | Issue API key |

#### Not wired yet

- Task creation, pipeline runs (need F03+)

---

### F02.1 — Preferences CRUD

**Commit:** `f6977e4`

#### What we built

- `user_preferences` table (one row per user)
- `GET /api/v1/users/me/preferences` — read (auto-creates defaults if missing)
- `PATCH /api/v1/users/me/preferences` — partial update

Stored fields include: output style, expertise level, preferred model, domain tags, constraints, default scope mode, default approval mode, change budget.

#### Why

Different developers want different AI behaviour. This is the persistent “how I like to work” profile.

#### User impact

- First visit: sensible defaults, no empty forms.
- You can tune style and constraints anytime via API (UI coming later).

#### App behaviour

Every future pipeline run will read these settings (via Layer 3 — see F02.4).

---

### F02.2 — Default policy on auth

**Commit:** `58b83ad`

#### What we built

On **register** and **login**, if no preference row exists, create one with safe defaults:

- Scope mode: `companion` ( cautious )
- Change budget: small (3 files max, no new files, no architecture changes)
- Approval: `step`
- Output style: `balanced`

#### Why

New users shouldn’t get “rewrite the repo” behaviour before they choose anything. Safe defaults prevent damage on day one.

#### User impact

You can use Prism immediately after signup without configuring anything.

#### App behaviour

Legacy users who registered before preferences existed get a row on next login — settings are not reset if they already have a row.

---

### F02.3 — Onboarding → scope policy

**Commit:** `2d20b7b`

#### What we built

- `POST /api/v1/users/me/onboarding` with wizard answers:
  - Task type (fix / feature / improve / greenfield)
  - Existing code (cursor / elsewhere / none)
  - Carefulness (minimal / normal / refactor OK)
  - Project connection (skip / bridge / manual)
- **Onboarding mapper** converts answers → preferences + scope policy

Example: “fix + cursor + minimal care” → companion mode, concise style, tight budget (2 files).

#### Why

Users think in goals (“I want to fix a bug”), not in `max_files_to_edit`. The wizard translates intent into backend rules.

#### User impact

One onboarding flow sets how aggressive Prism will be for months of usage.

#### App behaviour

Preferences row updated; scope policy returned in response for frontend to show summary.

---

### F02.4 — Preference injection (Layer 3)

**Commit:** `4505a3b`

#### What we built

- **Context Assembler** loads user preferences into **RunContext** on every run bootstrap
- **Scope policy** built from preferences (mode, budget, max prompts, output format)
- Optimizer hints and scope-guard constraints derived from preferences

#### Why

Preferences are useless if the pipeline ignores them. Layer 3 ensures every engine sees the same user policy.

#### User impact

When the full pipeline exists, your “concise + minimal fix” profile will actually produce smaller prompts and tighter scope — not just sit in the database.

#### App behaviour

```text
bootstrap_run_context(user_id, run_id, …)
  → load preferences
  → build RunContext { user_preferences, scope_policy }
  → (optional) save snapshot on run row
```

#### Not wired yet

- No public `POST /tasks` yet — assembler is tested and DI-ready, waiting for F03/F04 orchestrator to call it

---

### F02.5 — Preference learning from feedback

**Commit:** `80f7295`

#### What we built

- **PreferenceLearningService** analyzes feedback signals (rating, edit text, history)
- Detects patterns: domain keywords, recurring constraints (“type hints” ×3), style nudges from low ratings
- Updates preferences when patterns are strong enough

#### Why

If you repeatedly say “too verbose” or “add type hints,” the system should adapt instead of making you repeat yourself.

#### User impact

Over time, prompts align with your taste — *when learning is enabled* (see F02.6).

#### App behaviour

Rule-based (not LLM) pattern detection — predictable and testable.

#### Not wired yet

- No feedback API route yet (F15) — service exists and is tested; nothing calls it from HTTP until feedback flow ships

---

### F02.6 — Preference governance

**Commit:** `680a133` · **Migration:** `20250621_0004`

#### What we built

**Data model**

| Addition | Purpose |
|----------|---------|
| `learned_domain_tags`, `learned_constraints` | Separate AI-inferred settings from your manual ones |
| `auto_learn_preferences` | Opt-in learning (default **off**) |
| `onboarding_completed_at`, `onboarding_skipped` | Track wizard completion |
| `active_preset` | Remember which preset you applied |
| `change_budget_version` | Safe migration of budget schema |
| `last_learning_at` | Rate-limit learning updates |
| `project_preferences` table | Per-project overrides |
| `preference_audit_log` table | Change history |
| `prompt_runs.user_preferences_json` | Frozen snapshot per run |

**Services**

- **Effective preference merge** — manual + learned + project → one truth for each run
- **Presets** — minimal-fix, feature-work, greenfield-build
- **Policy preview** — read-only view of effective settings before a task
- **Audit logging** — every change records source (manual, onboarding, learning, preset, reset, project)

**API routes**

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/users/me/policy-preview?project_id=` | See effective policy |
| POST | `/users/me/onboarding/skip` | Skip wizard |
| PATCH | `/users/me/preferences/learning-settings` | Toggle auto-learn |
| POST | `/users/me/preferences/reset-learned` | Clear learned fields only |
| POST | `/users/me/preferences/reset-defaults` | Restore safe global defaults |
| GET | `/users/me/preferences/presets` | List presets |
| POST | `/users/me/preferences/presets/{id}` | Apply preset |
| GET | `/users/me/preferences/audit` | Change history |
| GET/PATCH/DELETE | `/projects/{id}/preferences` | Project overrides |

Preferences CRUD moved from `auth.py` to dedicated `preferences.py` router.

#### Why (thinking behind it)

1. **Manual vs learned split** — Users must trust the system. Learned junk shouldn’t overwrite explicit choices; you can reset learned without losing manual rules.
2. **Opt-in learning** — Privacy and control; no silent profile changes.
3. **Project overrides** — A monolith repo and a greenfield side project need different budgets; one global profile isn’t enough.
4. **Audit log** — Debuggability and trust (“what changed my settings?”).
5. **Run snapshots** — Reproducibility: compare runs even after you changed preferences.
6. **Presets** — Fast paths for common workflows without understanding every budget field.
7. **Policy preview** — Frontend can show “here’s what will happen” before starting a task.

#### How (architecture)

```text
UserPreference (manual + learned fields)
        ↓
ProjectPreference? (optional overrides for one project)
        ↓
EffectivePreferenceState
        ↓
RunContext Layer 3 + ScopePolicy
        ↓
Snapshot → prompt_runs.user_preferences_json
```

#### User impact

| Action | What you get |
|--------|--------------|
| Enable auto-learn | Feedback gradually shapes learned tags/constraints |
| Apply “minimal-fix” preset | Tight budget + concise style in one step |
| Set project preferences | That project’s runs use stricter/looser rules without changing global profile |
| Reset learned | Undo AI-inferred rules; keep your manual settings |
| View audit | See every change with source label |
| Preview policy | Confirm effective settings before running (especially with project id) |

#### App behaviour

- Learning skipped if `auto_learn_preferences = false` → returns `skipped_reason: auto_learn_disabled`
- Learning skipped if last update &lt; 60s ago → `rate_limited`
- Learning writes **learned_* fields** and may adjust output_style; manual tags/constraints untouched
- Onboarding POST now sets `onboarding_completed_at`; skip endpoint sets `onboarding_skipped = true`
- Context assembler persists snapshot when `persist_snapshot=true` and run row exists

#### Tests added

- `test_preference_governance.py` — full API coverage
- `test_effective_preference.py` — merge logic
- Updated learning, context assembler, scope builder tests

**Total:** 113 tests passing.

---

### F03.1 — Create task

**Commit:** `9cc9ef0`

#### What we built

- `POST /api/v1/tasks` — authenticated entry point for user requests
- Request body: `raw_input` (required, 1–32,000 chars), optional `project_id`
- Persists a row in the `tasks` table with status `created`
- Validates that `project_id` belongs to the logged-in user (404 if not)
- Rate-limited via existing `task_create` policy (20 requests / 60 seconds per user)
- Works with JWT and API key auth

**New files:** `schemas/task.py`, `services/task_service.py`, `api/routes/tasks.py`, `tests/test_tasks_api.py`

#### Why

Every Prism workflow starts with “here’s what I want to do.” Before parsing intent or building prompts, we need a durable task record that ties the request to a user (and optionally a project).

#### How (simple)

1. User sends `POST /tasks` with their idea in plain English.
2. Backend checks auth and rate limit.
3. If `project_id` is set, verify the user owns that project.
4. Insert task row: `status = created`, `intent_json = null` (filled later by F05).
5. Return the task id and metadata — frontend can poll or continue the flow.

#### User impact

- You can submit “Add refresh token support” (or any request) and get back a task id immediately.
- Linking a project tells Prism which codebase context applies (when indexing exists).
- Empty input is rejected; someone else’s project id is rejected.

#### App behaviour

```text
POST /api/v1/tasks
  → auth + rate limit
  → optional project ownership check
  → INSERT tasks (status: created)
  → 201 TaskResponse
```

Pipeline stages (parsing, scoping, etc.) are **not** started yet — that’s F04/F05.

#### Key endpoint

| Method | Path | Body | Response |
|--------|------|------|----------|
| POST | `/api/v1/tasks` | `{ "raw_input": "...", "project_id": "uuid?" }` | `201` TaskResponse |

#### Not wired yet

- F04 orchestrator
- Frontend “new task” UI

---

### F03.2 — Clarify missing info

**Commit:** `51fc54b`

#### What we built

- `POST /api/v1/tasks/{task_id}/clarify` — submit answers to pending clarification questions
- Request body: `{ "answers": { "<question>": "<answer>", ... } }`
- **`ParsedIntent` schema** (`schemas/intent.py`) — goal, complexity, domain, task_type, missing_info, sub_goals, clarifications
- **`clarification_merger` engine** — validates questions, merges answers, clears resolved items from `missing_info`
- Task must be in `clarifying` status with `intent_json` present
- Partial answers allowed — task stays `clarifying` until all questions answered
- When `missing_info` is empty → status becomes `parsing` and logs `pipeline.resume_requested` (F04 hook)

**New files:** `schemas/intent.py`, `engines/clarification_merger.py`, `tests/test_clarification_merger.py`, `tests/test_tasks_clarify_api.py`

#### Why

The Intent Parser deliberately stops when it lacks facts (auth provider, environment, etc.). Users must be able to answer without re-submitting the whole task. Merging into `intent_json.clarifications` preserves audit trail for downstream engines.

#### How (simple)

1. Pipeline (F05/F04) sets task to `clarifying` with questions in `intent_json.missing_info`.
2. User POSTs answers keyed by exact question text.
3. Backend validates each key matches a pending question and answer is non-empty.
4. Answered questions move to `clarifications`; removed from `missing_info`.
5. If questions remain → stay `clarifying`. If none → `parsing` + resume signal for orchestrator.

#### User impact

- Answer one question at a time or batch several.
- Wrong question text → clear error (must match exactly what Prism asked).
- When all questions answered, task is ready for the pipeline to continue.

#### App behaviour

```text
POST /api/v1/tasks/{id}/clarify
  → auth + write rate limit
  → load task (must be clarifying + have intent_json)
  → merge answers into intent_json
  → status: clarifying | parsing
  → 200 TaskResponse
```

#### Key endpoint

| Method | Path | Body | Response |
|--------|------|------|----------|
| POST | `/api/v1/tasks/{id}/clarify` | `{ "answers": { "Which auth provider?": "Auth0" } }` | `200` TaskResponse |

#### Not wired yet

- F04 orchestrator does not yet consume `pipeline.resume_requested`
- F05 Intent Parser does not yet populate `missing_info` automatically
- Frontend clarification UI

---

### F03.3 — Get task status & intent

**Commit:** `8b19faa`

#### What we built

- `GET /api/v1/tasks/{task_id}` — poll task status and parsed intent
- **`TaskDetailResponse`** — typed response with `parsed_intent: ParsedIntent | None` (not raw JSON blob)
- User-scoped lookup — 404 if task missing or belongs to another user
- Auth read rate limit + JWT/API key support

**New tests:** `tests/test_tasks_get_api.py` (7 tests)

#### Why

The frontend needs to poll while the pipeline runs: “Is it still clarifying? Did parsing finish? What questions remain?” Typed `ParsedIntent` makes polling responses self-documenting for the UI.

#### How (simple)

1. Authenticated GET with task id.
2. Load task scoped to user.
3. If `intent_json` exists → validate as `ParsedIntent`; else `parsed_intent: null`.
4. Return status, raw_input, timestamps, error_message.

#### User impact

- Poll one endpoint to see current pipeline stage (`status`) and structured intent.
- After clarifying, GET shows updated `clarifications` and cleared `missing_info`.
- New tasks without parsing yet return `parsed_intent: null`.

#### App behaviour

```text
GET /api/v1/tasks/{id}
  → auth + read rate limit
  → load task for user
  → 200 TaskDetailResponse
```

#### Key endpoint

| Method | Path | Response |
|--------|------|----------|
| GET | `/api/v1/tasks/{id}` | `200` TaskDetailResponse |

#### Not wired yet

- F04 orchestrator auto-creates runs
- Frontend task status UI

---

### F03.4 — Create prompt run

**Commit:** `96f4978`

#### What we built

- `POST /api/v1/tasks/{task_id}/runs` — create a durable `prompt_runs` row linked to a task
- Bootstraps run context via `ContextAssembler` — persists `scope_policy_json` + `user_preferences_json` snapshot
- `approval_mode` defaults from user preferences; optional override in request body
- Optional `graph_json` in request (for pre-built graphs / testing until F08)
- Optional `session_id` for multi-turn context (F05.3)
- **`PromptRunService`**, **`PromptRunResponse`** with typed `scope_policy`
- Bug fix: `ContextAssembler` now flushes `scope_policy_json` to DB

**New files:** `schemas/prompt_run.py`, `services/prompt_run_service.py`, `tests/test_prompt_runs_api.py`

#### Why

Tasks are the user request; runs are each planning/execution attempt. Storing scope policy and approval mode on the run makes exports and audits reproducible — you can see exactly what limits applied.

#### How (simple)

1. Verify task belongs to user.
2. Create `prompt_runs` row (`status: pending`).
3. Bootstrap context from user + project preferences → write scope policy + preference snapshot on run.
4. Return run id, status, typed scope policy.

#### User impact

- After creating a task, call `/runs` to start a tracked execution attempt.
- Each run remembers your change budget and approval settings at creation time.
- Multiple runs per task supported (e.g. retry after editing).

#### App behaviour

```text
POST /api/v1/tasks/{id}/runs
  → auth + write rate limit
  → INSERT prompt_runs
  → ContextAssembler bootstrap (scope + prefs snapshot)
  → 201 PromptRunResponse
```

#### Key endpoint

| Method | Path | Body | Response |
|--------|------|------|----------|
| POST | `/api/v1/tasks/{id}/runs` | `{ "approval_mode?", "session_id?", "graph_json?" }` | `201` PromptRunResponse |

#### Not wired yet

- F04 orchestrator auto-creates runs
- F08 graph builder populates `graph_json` automatically

---

### F03.5 — Get run & list nodes

**Commit:** `043c33c`

#### What we built

- `GET /api/v1/runs/{run_id}` — fetch run status, scope policy, and `graph_json`
- `GET /api/v1/runs/{run_id}/nodes` — list all nodes with full prompts, target files, model, results, and status
- **`PromptNodeRepository`** — list nodes for a run ordered by `exec_order`
- **`PromptNodeResponse`** schema + `build_prompt_node_response()` mapper
- **`PromptRunService.get_run()`** and **`list_run_nodes()`** — user-scoped via run ownership
- New **`runs`** router registered at `/api/v1/runs`

**New files:** `repositories/prompt_node_repository.py`, `api/routes/runs.py`, `tests/test_runs_get_api.py`

#### Why

The frontend needs to poll run progress and render the plan (graph + nodes) without re-fetching the whole task. Node listing exposes optimized prompts and execution results for approval UI (F11) and export (F12).

#### How (simple)

1. Verify run belongs to authenticated user.
2. For GET run → return `PromptRunResponse` (same shape as create).
3. For GET nodes → load all `prompt_nodes` for that run, ordered by execution order.
4. Foreign or unknown run id → 404.

#### User impact

- After creating a run, poll `/runs/{id}` to see status and graph as the pipeline fills them in.
- Call `/runs/{id}/nodes` to see each step’s prompts, target files, and completion state.
- Works with JWT or API key auth.

#### App behaviour

```text
GET /api/v1/runs/{id}
  → auth + read rate limit
  → load prompt_runs WHERE id AND user_id
  → 200 PromptRunResponse

GET /api/v1/runs/{id}/nodes
  → auth + read rate limit
  → verify run ownership
  → SELECT prompt_nodes ORDER BY exec_order
  → 200 list[PromptNodeResponse]
```

#### Key endpoints

| Method | Path | Response |
|--------|------|----------|
| GET | `/api/v1/runs/{id}` | `200` PromptRunResponse |
| GET | `/api/v1/runs/{id}/nodes` | `200` list[PromptNodeResponse] |

#### Not wired yet

- F04 orchestrator populates nodes automatically (F08)
- F12 export bundles run + nodes

---

### F03.6 — List runs for task

**Commit:** `574c870`

#### What we built

- `GET /api/v1/tasks/{task_id}/runs` — list all prompt runs for a task, newest first
- `PromptRunService.list_runs_for_task()` — verifies task ownership, returns `list[PromptRunResponse]`
- Empty list when task has no runs; 404 for foreign or unknown task

#### User impact

- UI can show run history and retry without storing run ids client-side.
- Works with JWT or API key auth.

#### Key endpoint

| Method | Path | Response |
|--------|------|----------|
| GET | `/api/v1/tasks/{id}/runs` | `200` list[PromptRunResponse] |

---

### Frontend — signup, login, dashboard

**Commits:** `0fe2793`, landing page work

#### What we built

- Marketing landing page
- Signup and login forms
- Token refresh handling
- Basic dashboard shell after login

#### User impact

You can create an account and land in the app in a browser.

#### Not wired yet

- Onboarding UI → `POST /users/me/onboarding`
- Settings UI → preferences, presets, learning toggle, audit
- Task creation UI

---

### Codebase indexing (F17–F20) — 2026-07-09

#### What was built

- **Four-stage indexer** in `backend/app/indexer/service.py`: file walk → structural parse → optional LLM summaries → optional Qdrant embeddings.
- **Import dependency graph** (`project_edges`) built from parsed imports; stack detection writes `stack_json`.
- **Project registry API** at `/api/v1/registry/projects` (connect, list, reindex, relevant-files).
- **Bridge integration:** events auto-register projects; remote mode pushes file batches when Docker cannot read the host filesystem.
- **Frontend:** live index status on dashboard and projects pages.

#### Why

Prompts need to know **which files matter** in a real repo. Without indexing, scope mode `indexed` cannot target the right paths. Bridge remote indexing solves ngrok / cross-device setups where the API runs in Docker but code lives on the developer machine.

#### How (plain English)

1. You open a project in Cursor (or connect a folder in the web UI).
2. Prism walks the tree, skips `node_modules` and `.gitignore` entries, hashes each file.
3. For each file it extracts function/class names and imports (tree-sitter when available).
4. It builds a graph of which file imports which, and guesses stack (FastAPI, Next.js, etc.) from config files.
5. Status becomes **`ready_fast`** — enough for relevant-file search.
6. If `GOOGLE_API_KEY` is set, it optionally summarizes files and stores embeddings for semantic search.

#### User impact

- Dashboard shows **“Scanning files…”** then **“N files indexed”**.
- Projects page lists connected repos with index status.
- API can answer “which files relate to this task?” before the full prompt pipeline exists.

#### App behaviour

| Trigger | Backend action |
|---------|----------------|
| `workspace_opened` (Bridge) | Auto-create project, start fast scan (local or remote) |
| `POST /registry/projects` | Manual connect + fast scan |
| `file_changed` (local mount) | Incremental re-index one file |
| `file_changed` (remote) | Bridge pushes delta batch; status stays `ready_fast` |
| `git_commit` | Full fast rescan |
| `POST .../reindex` | User-triggered fast or deep scan |

**Deep dive:** [CODEBASE_INDEXING.md](./CODEBASE_INDEXING.md)

---

## What’s next

Build order from the feature tracker:

```text
F04 (orchestrator) → F05 (intent parser) → …
```

**Immediate gaps:**

| Gap | Feature | Effect today |
|-----|---------|--------------|
| No orchestrator | F04 | Runs created manually; pipeline doesn't auto-advance |
| No intent parser | F05 | Nothing auto-sets `clarifying` + `missing_info` yet |
| No graph builder | F08 | `graph_json` and nodes must be seeded manually until F08 |
| No feedback API | F15 | Learning service never triggered by user actions |
| Retriever not in runs | F07.5 | Relevant files not attached to prompt runs yet |
| No task/run UI polish | Frontend | Task UI exists; export / pipeline UI incomplete |

---

## Appendix — File map (F02 governance)

Quick pointer for developers:

| Area | Location |
|------|----------|
| Migration | `backend/alembic/versions/20250621_0004_preference_governance.py` |
| Effective merge | `backend/app/engines/effective_preference.py` |
| Presets | `backend/app/core/preference_presets.py` |
| Preferences API | `backend/app/api/routes/preferences.py` |
| Project prefs API | `backend/app/api/routes/projects.py` |
| Context bootstrap | `backend/app/services/context_assembler.py` |
| Learning | `backend/app/services/preference_learning_service.py` |
| Change budget schema | `backend/app/schemas/change_budget.py` |
| Indexer service | `backend/app/indexer/service.py` |
| Registry API | `backend/app/api/routes/registry.py` |
| Bridge index push | `backend/app/api/routes/bridge_index.py` |
| Bridge events | `backend/app/bridge/event_handler.py` |
| Indexing design doc | `docs/CODEBASE_INDEXING.md` |

---

*This document is the human-facing record of Prism development. Update it whenever you ship.*
