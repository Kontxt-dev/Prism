# Prism

**Prompt orchestration platform** — plans, scopes, and optimizes prompts for Cursor, Claude, and GPT. Local-first, Docker-ready.

> Turn vague ideas into safe, scoped prompts without rewriting your whole codebase.

## What it does

- Parses user intent and detects missing information
- Enforces change budgets to prevent over-refactoring
- Builds execution graphs of optimized sub-prompts
- Indexes connected codebases for file-targeted prompts
- Exports Cursor-ready prompt bundles (Copy Mode)
- Learns from feedback over time

## Repo structure

```text
Prism/
├── backend/          FastAPI application
│   ├── .env          Backend secrets & config (not committed)
│   └── .env.example
├── frontend/         Next.js product app (login/dashboard) — marketing is separate `web` repo
│   ├── .env.local    Frontend config (not committed)
│   └── .env.example
├── bridge/           Cursor workspace sync (host-only)
├── docs/             Architecture & feature tracker
├── docker-compose.yml
└── scripts/compose.sh   Docker helper (loads backend/.env)
```

## Quick start

```bash
# 1. Copy environment templates
cp backend/.env.example backend/.env
cp frontend/.env.example frontend/.env.local
# Edit backend/.env — set GOOGLE_API_KEY, WORKSPACE_HOST_PATH, JWT_SECRET, etc.

# 2. Start backend services (Postgres, Redis, Qdrant, API)
./scripts/compose.sh up --build

# 3. Start the frontend locally (separate terminal)
cd frontend
npm install
npm run dev

# 4. Open
#    API docs  → http://localhost:8000/docs
#    Frontend  → http://localhost:3000
```

The frontend runs outside Docker for faster hot reload. It reads `NEXT_PUBLIC_API_URL` from `frontend/.env.local` (default `http://localhost:8000`).

### Environment files

| File | Purpose |
|------|---------|
| `backend/.env` | API, database, Redis, Qdrant, LLM keys, JWT, workspace path |
| `frontend/.env.local` | `NEXT_PUBLIC_API_URL` — where the browser calls the API |

For **ngrok / remote testing**, set `API_BASE_URL` and `FRONTEND_URL` in `backend/.env`, and `NEXT_PUBLIC_API_URL` in `frontend/.env.local` to your public URLs.

### Connect Cursor (one-click)

1. Open **Connections** → click **Connect** on Cursor.
2. If Bridge is already installed, pairing completes automatically.
3. If not, download **Install-Prism-Bridge.command** (Mac) or the Bridge binary, run it once, then click **Connect** again.
4. Restart Cursor once — Prism MCP tools appear under MCP settings.

**Dev: build Bridge binaries** (required for download endpoint):

```bash
# Requires Go 1.22+
./scripts/build-bridge.sh
# Or install Bridge locally for testing:
cd bridge && make install-dev
```

Bridge runs a background daemon on `127.0.0.1:3737` so the web app can pair without terminal commands.

## Docs

- [System Architecture](docs/ARCHITECTURE.md)
- [Codebase Indexing](docs/CODEBASE_INDEXING.md) — fast scan, graph, remote Bridge push, retrieval
- [Implementation Log](docs/IMPLEMENTATION_LOG.md) — **what’s built, why, and how it affects you** (updated on every commit)
- [Backend Feature Tracker](docs/BACKEND_FEATURES.md) — 20 features, 102 sub-items
- [Coding Standards](docs/CODING_STANDARDS.md) — SOLID, logging, DB, patterns

### Running tests

```bash
# Docker (recommended — matches CI)
./scripts/test.sh

# Local host (requires Postgres on localhost:5432)
TEST_DATABASE_URL='postgresql+asyncpg://prism:prism@localhost:5432/prism' \
  cd backend && .venv/bin/pytest -q
```

## Stack

| Layer | Tech |
|-------|------|
| Backend | FastAPI, SQLAlchemy, Celery, LiteLLM, LangGraph |
| Frontend | Next.js 14, React Flow, shadcn/ui |
| Data | PostgreSQL, Redis, Qdrant |
| Infra | Docker Compose → Railway |

## License

Private — all rights reserved.
