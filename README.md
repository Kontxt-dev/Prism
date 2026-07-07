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
├── frontend/         Next.js web UI
├── bridge/           Cursor workspace sync (host-only, Phase 3)
├── docs/             Architecture & feature tracker
├── docker-compose.yml
└── .env.example
```

## Quick start

```bash
# 1. Copy environment template
cp .env.example .env

# 2. Start backend services (Postgres, Redis, Qdrant, API)
docker compose up --build

# 3. Start the frontend locally (separate terminal)
cd frontend
npm install
npm run dev

# 4. Open
#    API docs  → http://localhost:8000/docs
#    Frontend  → http://localhost:3000
```

The frontend runs outside Docker for faster hot reload. It talks to the API at `http://localhost:8000` (set `NEXT_PUBLIC_API_URL` in `.env` if you need a different URL).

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
- [Implementation Log](docs/IMPLEMENTATION_LOG.md) — **what’s built, why, and how it affects you** (updated on every commit)
- [Backend Feature Tracker](docs/BACKEND_FEATURES.md) — 20 features, 100 sub-items
- [Coding Standards](docs/CODING_STANDARDS.md) — SOLID, logging, DB, patterns

## Stack

| Layer | Tech |
|-------|------|
| Backend | FastAPI, SQLAlchemy, Celery, LiteLLM, LangGraph |
| Frontend | Next.js 14, React Flow, shadcn/ui |
| Data | PostgreSQL, Redis, Qdrant |
| Infra | Docker Compose → Railway |

## License

Private — all rights reserved.
