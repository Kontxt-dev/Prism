# Prism — Coding Standards

> Governs all backend implementation. Follow [BACKEND_FEATURES.md](./BACKEND_FEATURES.md) for *what* to build; this doc defines *how*.

---

## 1. Principles

| Principle | Rule |
|-----------|------|
| **SOLID** | Single responsibility per module. Extend via new classes, not conditionals. Depend on abstractions (protocols/interfaces). |
| **DRY** | Shared logic lives once: mixins, base repositories, base services, enums. No copy-pasted query blocks. |
| **YAGNI** | Build only what the current sub-feature requires. No speculative abstractions. |
| **Minimal comments** | Code names and types explain intent. Comment only non-obvious business rules or external constraints. |
| **Log everything meaningful** | Every HTTP request, DB mutation, pipeline transition, LLM call, and error is structured-logged. |

---

## 2. Backend directory layout

```text
backend/
├── alembic/
│   ├── versions/              # One migration per schema change, never edit applied migrations
│   └── env.py
├── alembic.ini
├── app/
│   ├── main.py                # App factory, lifespan, middleware registration
│   ├── config.py              # pydantic-settings only — no secrets in code
│   │
│   ├── api/
│   │   ├── router.py          # Aggregates route modules
│   │   ├── dependencies.py    # FastAPI Depends: db session, auth, logger context
│   │   ├── middleware/        # Cross-cutting HTTP concerns
│   │   └── routes/            # Thin handlers — delegate to services
│   │
│   ├── core/
│   │   ├── enums.py           # StrEnum domain values (single source of truth)
│   │   ├── exceptions.py      # Domain exceptions + HTTP mapping
│   │   └── logging.py         # structlog config, context binding helpers
│   │
│   ├── db/
│   │   ├── base.py            # DeclarativeBase, metadata naming conventions
│   │   ├── session.py         # Async engine, session factory, get_db dependency
│   │   ├── mixins.py          # UUIDPrimaryKey, Timestamp, UserOwned mixins
│   │   └── models/            # SQLAlchemy ORM — one file per aggregate
│   │
│   ├── schemas/               # Pydantic request/response DTOs (API boundary)
│   │
│   ├── repositories/          # Data access — one repo per aggregate
│   │   └── base.py
│   │
│   ├── services/              # Business logic — orchestrate repos + engines
│   │
│   ├── engines/               # Pipeline stages (F05–F11) — pure logic, inject deps
│   ├── indexer/               # Codebase indexing (F18–F19)
│   └── bridge/                # Bridge event handlers (F20)
│
└── requirements.txt
```

### Layer rules

| Layer | Responsibility | Must NOT |
|-------|----------------|----------|
| **routes** | HTTP validation, status codes, call service | Contain business logic or raw SQL |
| **schemas** | API input/output shapes | Import SQLAlchemy models |
| **services** | Business rules, transactions, logging actions | Know about HTTP |
| **repositories** | CRUD, queries, flush/commit delegated to service | Contain business rules |
| **engines** | Single pipeline stage logic | Access HTTP or DB directly — receive context via args |
| **models** | DB schema mapping | Contain validation logic beyond constraints |

---

## 3. Design patterns

### 3.1 Repository pattern

All database access goes through repositories extending `BaseRepository[T]`.

```python
class UserRepository(BaseRepository[User]):
    async def get_by_api_key_prefix(self, prefix: str) -> User | None: ...
```

Services receive repositories via constructor injection (FastAPI `Depends` wires them).

### 3.2 Service layer

One service per aggregate or use-case: `UserService`, `TaskService`, `PipelineOrchestrator`.

Services:
- Open transaction scope (session)
- Bind logger context (`user_id`, `task_id`)
- Call repositories and engines
- Raise domain exceptions (never HTTPException in services)

### 3.3 Strategy pattern — pipeline engines

Each engine implements a protocol:

```python
class IntentParserProtocol(Protocol):
    async def parse(self, ctx: RunContext) -> ParsedIntent: ...
```

Swap implementations (LLM vs rule-based) without changing orchestrator.

### 3.4 Factory — graph templates

`GraphTemplateFactory` returns node DAG shape based on `ScopeMode` (companion / indexed / greenfield).

### 3.5 Dependency injection

FastAPI `Depends` for:
- `get_db_session`
- `get_current_user`
- `get_logger`
- Repository and service factories

No global mutable state except configured singletons (engine, redis pool) created in lifespan.

### 3.6 Unit of Work

SQLAlchemy `AsyncSession` is the unit of work. Services call `await session.commit()` once per use-case at the end. Repositories only `flush()` when IDs are needed mid-transaction.

---

## 4. Naming conventions

| Item | Convention | Example |
|------|------------|---------|
| Files | snake_case | `intent_parser.py` |
| Classes | PascalCase | `IntentParserService` |
| Functions | snake_case | `create_task` |
| Constants / enums | UPPER_SNAKE or StrEnum | `TaskStatus.PARSING` |
| DB tables | plural snake_case | `prompt_runs` |
| DB columns | snake_case | `api_key_hash` |
| API paths | kebab or snake plural | `/api/v1/tasks` |
| Pydantic schemas | `{Entity}{Action}Request/Response` | `TaskCreateRequest` |
| Migrations | `{date}_{seq}_{description}` | `20250621_0001_initial_schema` |

---

## 5. Database design

### 5.1 Rules

- **UUID v4** primary keys on all entities (`gen_random_uuid()`).
- **TIMESTAMPTZ** for every timestamp — never naive datetime.
- **`created_at` + `updated_at`** on all mutable tables via `TimestampMixin`.
- **Foreign keys** with explicit `ON DELETE` (`CASCADE` for owned children, `SET NULL` for optional refs).
- **Indexes** on every FK column and common filter columns (`user_id`, `status`, `created_at`).
- **JSONB** for flexible structured data (`intent_json`, `graph_json`) — add GIN index when queried.
- **TEXT[]** for string lists (`target_files`, `domain_tags`).
- **CHECK constraints** for bounded values (ratings 1–5, quality_score 0–1).
- **UNIQUE** constraints for natural keys (`user_id + root_path`, `run_id + node_key`).
- **No soft delete in v1** — hard delete with CASCADE; add `deleted_at` only when a feature requires it.

### 5.2 Schema ownership

Each SQLAlchemy model file owns one aggregate. Alembic autogenerate is a hint — always review generated migrations by hand.

### 5.3 Migration strategy

```text
1. Change SQLAlchemy model in app/db/models/
2. alembic revision --autogenerate -m "add_x_to_y"
3. Review migration — verify indexes, constraints, downgrades
4. alembic upgrade head
5. Never modify a migration already pushed to shared main
```

**Rules:**
- One logical change per migration when possible.
- Every migration must have a working `downgrade()`.
- Destructive changes require a data migration step in the same revision.
- Run migrations in Docker entrypoint or CI before app start.

### 5.4 Enum storage

Domain enums live in `app/core/enums.py` as `StrEnum`. DB stores `VARCHAR` with length headroom. PostgreSQL native ENUMs are avoided to simplify adding values.

---

## 6. Logging strategy

### 6.1 Library

**structlog** — JSON in production, colored console in development.

### 6.2 Required context fields

Every log line should carry as many as apply:

| Field | When |
|-------|------|
| `correlation_id` | Every HTTP request and derived async work |
| `user_id` | Authenticated actions |
| `task_id`, `run_id`, `node_key` | Pipeline operations |
| `project_id` | Indexer / bridge events |
| `event` | Stable snake_case action name |
| `duration_ms` | Completed operations |

### 6.3 What to log

| Level | Events |
|-------|--------|
| **INFO** | Request started/completed, user created, task created, pipeline stage entered/exited, approval granted, index started/completed, LLM call completed |
| **WARNING** | Rate limit hit, retry attempt, missing optional context, index partial failure |
| **ERROR** | Unhandled exception, LLM failure after retries, migration failure, auth failure |
| **DEBUG** | SQL query details (dev only), full prompt text (dev only, never prod) |

### 6.4 Event naming

Stable `event` keys for filtering:

```text
http.request.started
http.request.completed
user.created
task.created
pipeline.stage.started
pipeline.stage.completed
llm.call.completed
db.migration.applied
index.scan.completed
bridge.event.received
```

### 6.5 Usage in code

```python
from app.core.logging import get_logger, bind_context

logger = get_logger(__name__)

async def create_task(...):
    bind_context(user_id=str(user.id))
    logger.info("task.created", task_id=str(task.id), status=task.status)
```

### 6.6 Middleware

- `CorrelationIdMiddleware` — reads or generates `X-Correlation-ID`, stores in contextvars.
- `RequestLoggingMiddleware` — logs start/end with method, path, status, duration.

### 6.7 Never log

- Full API keys or hashes
- Raw `.env` contents
- Full user source code from indexer (log path + hash only)

---

## 7. Error handling

Domain exceptions in `app/core/exceptions.py`:

```python
class NotFoundError(DomainError): ...
class UnauthorizedError(DomainError): ...
class ConflictError(DomainError): ...
class ValidationError(DomainError): ...
```

Global exception handler in `main.py` maps to HTTP status + structured error response:

```json
{
  "error": "not_found",
  "message": "Task not found",
  "correlation_id": "..."
}
```

Log all errors with `logger.error("...", exc_info=True)`.

---

## 8. API conventions

- Prefix: `/api/v1`
- Pagination: `?limit=20&offset=0` (add when lists ship)
- Auth header: `Authorization: Bearer <api_key>`
- Success responses use Pydantic response models
- `422` for validation, `401` auth, `403` forbidden, `404` not found, `409` conflict, `429` rate limit

---

## 9. Async rules

- All DB I/O via `asyncpg` + `AsyncSession`
- All route handlers `async def`
- CPU-bound work (tree-sitter) → Celery worker, not API process
- Redis via `redis.asyncio`

---

## 10. Security coding

- Hash API keys with bcrypt; store prefix for lookup
- Parameterized queries only (SQLAlchemy ORM)
- User-scope every query with `user_id` filter from auth context
- Rate limit on task creation and LLM routes
- Read-only volume mount for `/workspace`

---

## 11. Testing conventions (when added)

- Unit tests: engines and services with mocked repos
- Integration tests: API routes with test DB
- Fixtures in `tests/conftest.py`
- No tests that only assert `200 OK` on health — test behavior

---

## 12. Feature implementation checklist

Before marking a BACKEND_FEATURES sub-feature `[x]`:

- [ ] Service + repository (if persistent)
- [ ] Pydantic schemas for API boundary
- [ ] Route handler (thin)
- [ ] Migration (if schema change)
- [ ] Structured logs at INFO for primary action
- [ ] Domain exception for failure paths
- [ ] User scoping on all queries

---

## 13. File-to-feature map

| Directory | Features |
|-----------|----------|
| `app/api/routes/users.py` | F01, F02 |
| `app/api/routes/tasks.py`, `runs.py` | F03 |
| `app/services/pipeline.py` | F04 |
| `app/engines/intent_parser.py` | F05 |
| `app/engines/scope_guard.py` | F06 |
| `app/services/context_assembler.py` | F07 |
| `app/engines/graph_builder.py` | F08 |
| `app/engines/context_selector.py` | F09 |
| `app/engines/optimizer.py` | F10 |
| `app/services/approval.py` | F11 |
| `app/services/output_router.py` | F12 |
| `app/workers/` | F13 |
| `app/services/llm_gateway.py` | F14 |
| `app/services/result_processor.py` | F15 |
| `app/services/memory.py` | F16 |
| `app/api/routes/projects.py` | F17 |
| `app/indexer/` | F18, F19 |
| `app/bridge/` | F20 |

---

*All contributors and agents implement against this document and BACKEND_FEATURES.md.*
