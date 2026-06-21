# PromptOS — Complete System Architecture

> **Version:** 1.0  
> **Status:** Production-ready design (local-first)  
> **Last updated:** June 2026

---

## Table of Contents

1. [Executive Summary](#1-executive-summary)
2. [Vision & Goals](#2-vision--goals)
3. [Problem Statement](#3-problem-statement)
4. [Core Principles](#4-core-principles)
5. [What PromptOS Is (and Is Not)](#5-what-promptos-is-and-is-not)
6. [High-Level Architecture](#6-high-level-architecture)
7. [Core Pipeline — Request Lifecycle](#7-core-pipeline--request-lifecycle)
8. [Engine Specifications](#8-engine-specifications)
9. [Context Awareness System](#9-context-awareness-system)
10. [Codebase Awareness Layer (Hybrid 2+3)](#10-codebase-awareness-layer-hybrid-23)
11. [User Modes & Onboarding](#11-user-modes--onboarding)
12. [End-to-End User Journey](#12-end-to-end-user-journey)
13. [Tech Stack](#13-tech-stack)
14. [Infrastructure & Docker](#14-infrastructure--docker)
15. [Database Schema](#15-database-schema)
16. [API Reference](#16-api-reference)
17. [Storage Map](#17-storage-map)
18. [Security & Privacy](#18-security--privacy)
19. [Project Structure](#19-project-structure)
20. [Build Phases & Roadmap](#20-build-phases--roadmap)
21. [Deployment Path](#21-deployment-path)
22. [Design Decisions & Rationale](#22-design-decisions--rationale)
23. [Glossary](#23-glossary)

---

## 1. Executive Summary

**PromptOS** is a local-first **prompt orchestration platform** that sits between the user and AI coding tools (Cursor, Claude Code, GPT, etc.). It does not replace those tools — it makes them safer, cheaper, and more effective.

When a user describes a vague idea or task, PromptOS:

1. **Parses intent** — extracts goal, complexity, missing information
2. **Scopes the change** — enforces minimal-change budgets to prevent over-refactoring
3. **Builds an execution graph** — breaks work into ordered, parallelizable prompt nodes
4. **Optimizes prompts** — adds constraints, verification steps, and learned patterns
5. **Uses codebase awareness** — indexes the user's project to target the right files
6. **Routes output** — generates Cursor-ready scoped prompts OR executes via LLM directly
7. **Learns over time** — stores successful patterns and improves per-user

**Core positioning:**

> PromptOS helps you turn vague ideas into safe, scoped prompts for Cursor and Claude — without rewriting your whole project.

---

## 2. Vision & Goals

### 2.1 Primary Vision

Build the **middleware layer for AI-assisted development** — a system that thinks about *how* to ask, not just *what* to ask.

### 2.2 Product Goals

| Goal | Description | Success Metric |
|------|-------------|----------------|
| **Safe prompting** | Prevent over-architecture and unnecessary refactors | < 5% of runs trigger user "too much change" feedback |
| **Token efficiency** | Reduce wasted tokens in Cursor/Claude | 30–50% fewer tokens per task vs raw prompts |
| **Codebase awareness** | Know enough about the repo to scope changes correctly | Relevant file hit rate > 80% |
| **Friendly onboarding** | New users productive in < 60 seconds | Time-to-first-useful-prompt < 1 min |
| **Learning system** | Improve prompts per user over time | Quality score trend upward after 5+ runs |
| **Local-first** | Run entirely on user's machine via Docker | Zero cloud dependency for core flow |
| **Tool agnostic** | Work with Cursor, Claude, GPT, Ollama | Support 3+ output targets |

### 2.3 Technical Goals

| Goal | Description |
|------|-------------|
| **Modular engines** | Each pipeline stage is an independent, testable service |
| **Parallel execution** | Independent prompt nodes run concurrently via Celery |
| **Observable** | Every LLM call traced in Langfuse with cost and latency |
| **Extensible** | Swap models via LiteLLM string change; add MCP tools without rewrite |
| **Deployable** | Same Docker images from local dev to Railway production |

### 2.4 Non-Goals (Explicitly Out of Scope for v1)

- Replacing Cursor/Claude as the code execution environment
- Reading Cursor's internal semantic index (not exposed via API)
- Sending the entire codebase to an LLM on every request
- Auto-editing files without user approval
- Building a general-purpose chat interface

---

## 3. Problem Statement

### 3.1 The Problem

Developers using Cursor, Claude Code, or GPT face three recurring issues:

1. **Vague prompts → bad results**  
   "Add auth to my app" produces over-engineered, architecture-level changes when the user only wanted a small JWT endpoint.

2. **Token waste**  
   A poorly scoped prompt causes the LLM to read, analyze, and rewrite far more code than necessary — burning tokens and money.

3. **No memory across sessions**  
   Every conversation starts from zero. The system doesn't learn that this user prefers TypeScript, minimal changes, or specific patterns.

### 3.2 The Gap Cursor/Claude Don't Fill

Cursor and Claude Code are excellent at **executing** within a codebase. They are not designed to:

- Plan multi-step prompt strategies before execution
- Enforce change budgets ("max 3 files, no refactor")
- Learn from rejected vs accepted prompt patterns
- Generate scoped, copy-paste-ready prompts for another tool

PromptOS fills this gap.

### 3.3 The New-User Risk

When a brand-new PromptOS user has an existing codebase, PromptOS starts **blind**. Without codebase awareness or scope guardrails, it may generate "perfect but huge" prompts that cause Cursor to:

- Refactor unrelated modules
- Introduce new architecture patterns
- Touch dozens of files
- Consume excessive tokens

**Solution:** Scope Guard + Companion Mode + hybrid codebase indexing.

---

## 4. Core Principles

### Principle 1: Prompt Scoper, Not Second Architect

For existing codebases, PromptOS is a **safety layer** that helps users ask smaller, better questions — not a system that redesigns their app.

### Principle 2: Cursor Executes, PromptOS Plans

PromptOS generates the plan and prompts. Cursor/Claude/GPT execute with their own deep repo knowledge. Division of labor, not duplication.

### Principle 3: Conservative by Default

New users get:
- Minimal change budget (max 3 files)
- Step-by-step approval
- Copy Mode (scoped prompts, not direct execution)
- Architecture changes forbidden

Users opt into broader changes explicitly.

### Principle 4: Enough Context, Not All Context

Never dump the full repo into a prompt. Retrieve only relevant files, summaries, and patterns within a strict token budget.

### Principle 5: Learn From Feedback

Every accepted/rejected prompt, user edit, and quality score feeds back into the Memory Engine to improve future optimization.

### Principle 6: Local-First, Cloud-Optional

Build and run locally in Docker first. Deploy to cloud only when validated. Bridge runs on host; core services in containers.

---

## 5. What PromptOS Is (and Is Not)

### PromptOS IS

| Capability | Description |
|------------|-------------|
| Intent parser | Understands what the user wants to accomplish |
| Prompt planner | Breaks tasks into a dependency graph of sub-prompts |
| Prompt optimizer | Improves clarity, adds constraints, verification steps |
| Scope enforcer | Limits file changes, refactors, and architecture changes |
| Codebase indexer | Builds lightweight repo map for file targeting |
| Cursor companion | Generates copy-ready scoped prompts |
| Learning engine | Remembers what worked and what didn't per user |
| Approval workflow | Lets users review/edit before execution |

### PromptOS IS NOT

| Anti-pattern | Why |
|--------------|-----|
| A chat interface | Not a back-and-forth conversation with an LLM |
| A code editor | Does not write/edit files directly (Copy Mode default) |
| A Cursor replacement | Cursor executes; PromptOS plans |
| A full codebase mirror | Indexes relevant slices, not entire repo contents |
| An autonomous agent | Requires user approval at key gates |

---

## 6. High-Level Architecture

### 6.1 System Layers (ASCII)

```
┌─────────────────────────────────────────────────────────────────────────┐
│                           CLIENT LAYER                                   │
├──────────────────────────────┬──────────────────────────────────────────┤
│   Web UI (Next.js)           │   Cursor Bridge (local companion)         │
│   - task input               │   - workspace detection                   │
│   - graph visualization      │   - file change events                    │
│   - approval panel           │   - feedback signals                      │
│   - copy-to-Cursor output    │   - optional selected code                │
└──────────────┬───────────────┴──────────────────┬───────────────────────┘
               │ REST / SSE / WebSocket            │ local HTTP
               ▼                                   ▼
┌─────────────────────────────────────────────────────────────────────────┐
│                         API GATEWAY (FastAPI)                            │
│   Auth · Rate limits · Task CRUD · Project sync · WebSocket hub          │
└──┬──────────┬──────────┬──────────┬──────────┬──────────┬────────────────┘
   │          │          │          │          │          │
   ▼          ▼          ▼          ▼          ▼          ▼
┌──────┐ ┌────────┐ ┌────────┐ ┌────────┐ ┌────────┐ ┌──────────────┐
│Intent│ │ Scope  │ │ Graph  │ │Context │ │Optimiz-│ │ Approval     │
│Parser│ │ Guard  │ │Builder │ │Selector│ │er      │ │ Gate         │
└──┬───┘ └───┬────┘ └───┬────┘ └───┬────┘ └───┬────┘ └──────┬───────┘
   │         │          │          │          │             │
   └─────────┴──────────┴──────────┴──────────┘             │
                              │                            │
                              ▼                            ▼
                    ┌──────────────────┐         ┌─────────────────┐
                    │ Execution Engine │         │ Output Router   │
                    │ (Celery workers) │         │ Copy / Integrate│
                    └────────┬─────────┘         └────────┬────────┘
                             │                            │
                             ▼                            ▼
                    ┌──────────────────┐         ┌─────────────────┐
                    │ Result Processor │         │ Cursor / Claude │
                    │ + Quality Judge  │         │ / GPT (external)│
                    └────────┬─────────┘         └─────────────────┘
                             │
                             ▼
                    ┌──────────────────┐
                    │ Memory Engine    │
                    └──────────────────┘

┌─────────────────────────────────────────────────────────────────────────┐
│                    CODEBASE AWARENESS LAYER                              │
├──────────────────────────────┬──────────────────────────────────────────┤
│   Project Indexer (Option 2) │   Bridge Sync Service (Option 3)        │
│   - repo tree · stack detect   │   - workspace events · incremental sync │
│   - symbol map · embeddings    │   - active project registry             │
└──────────────────────────────┴──────────────────────────────────────────┘

┌─────────────────────────────────────────────────────────────────────────┐
│                         DATA & OBSERVABILITY                             │
│   PostgreSQL · Redis · Qdrant · Langfuse                                 │
└─────────────────────────────────────────────────────────────────────────┘
```

### 6.2 Component Interaction (Mermaid)

```mermaid
flowchart TB
    subgraph Client["Client Layer"]
        UI["Web UI<br/>(Next.js)"]
        Bridge["Cursor Bridge<br/>(Host Machine)"]
    end

    subgraph Gateway["API Gateway"]
        API["FastAPI<br/>REST + WebSocket"]
    end

    subgraph Engines["Processing Engines"]
        IP["Intent Parser"]
        SG["Scope Guard"]
        GB["Graph Builder"]
        CA["Context Assembler"]
        CS["Context Selector"]
        OP["Optimizer"]
        AG["Approval Gate"]
    end

    subgraph Execution["Execution Layer"]
        OR["Output Router"]
        EE["Execution Engine<br/>(Celery)"]
        RP["Result Processor"]
        ME["Memory Engine"]
    end

    subgraph Codebase["Codebase Awareness"]
        IDX["Project Indexer"]
        BS["Bridge Sync"]
    end

    subgraph External["External Systems"]
        Cursor["Cursor / Claude / GPT"]
        LLM["LLM Providers<br/>(via LiteLLM)"]
    end

    subgraph Data["Data Layer"]
        PG["PostgreSQL"]
        RD["Redis"]
        QD["Qdrant"]
        LF["Langfuse"]
    end

    UI --> API
    Bridge --> API
    Bridge --> BS
    BS --> IDX

    API --> IP --> SG --> CA --> GB --> CS --> OP --> AG
    AG --> OR
    OR -->|Copy Mode| UI
    OR -->|Execute Mode| EE
    EE --> LLM
    UI -->|User copies prompt| Cursor
    EE --> RP --> ME
    ME --> QD
    ME --> PG

    CA --> IDX
    CA --> RD
    CA --> PG
    EE --> LF
    IDX --> QD
    IDX --> PG
```

### 6.3 Data Flow Overview (Mermaid)

```mermaid
sequenceDiagram
    participant U as User
    participant UI as Web UI
    participant B as Cursor Bridge
    participant API as FastAPI
    participant ENG as Engines
    participant IDX as Indexer
    participant C as Cursor/Claude

    U->>UI: Enter task
    B->>API: workspace_opened event
    API->>IDX: Trigger index
    IDX-->>API: ProjectProfile ready

    UI->>API: POST /tasks
    API->>ENG: Run pipeline
    ENG->>ENG: Intent → Scope → Graph → Optimize
    ENG-->>UI: Plan ready (WebSocket)

    U->>UI: Approve plan
    UI->>API: POST /runs/{id}/approve

    alt Copy Mode
        API-->>UI: Cursor-ready prompt bundle
        U->>C: Paste scoped prompt
        C->>C: Execute with repo context
        U->>UI: Submit feedback
    else Execute Mode
        API->>ENG: Celery execution
        ENG-->>UI: Stream results
    end

    ENG->>ENG: Memory update
```

---

## 7. Core Pipeline — Request Lifecycle

Every user task flows through a **10-stage pipeline**. Each stage is an independent engine with defined inputs, outputs, and failure behavior.

```
User Input
    │
    ▼
[1] Intent Parser        → goal, complexity, domain, missing info, sub-goals
    │
    ▼
[2] Scope Guard          → change budget, mode, architecture lock
    │
    ▼
[3] Context Assembler    → merge 5 context layers into RunContext
    │
    ▼
[4] Graph Builder        → LangGraph DAG of prompt nodes
    │
    ▼
[5] Context Selector     → trim context to token budget per node
    │
    ▼
[6] Optimizer            → DSPy + Qdrant few-shot + user prefs
    │
    ▼
[7] Approval Gate        → auto / step / full review
    │
    ▼
[8] Output Router        → copy mode OR direct execution
    │
    ├── Copy Mode        → scoped Cursor/Claude prompts (default for existing code)
    │
    └── Execute Mode     → Celery workers → LiteLLM → external models
    │
    ▼
[9] Result Processor     → quality score, store results
    │
    ▼
[10] Memory Engine       → embed, learn, update user prefs
```

### Pipeline State Machine

```mermaid
stateDiagram-v2
    [*] --> Created: User submits task
    Created --> Parsing: Intent Parser runs
    Parsing --> Clarifying: missing_info detected
    Clarifying --> Parsing: User answers
    Parsing --> Scoping: Intent complete
    Scoping --> Planning: Scope Guard sets policy
    Planning --> Optimizing: Graph built
    Optimizing --> AwaitingApproval: Prompts optimized
    AwaitingApproval --> Executing: User approves
    AwaitingApproval --> Planning: User edits plan
    Executing --> Processing: Nodes complete
    Processing --> Completed: Results stored
    Completed --> [*]: Memory updated

    Parsing --> Failed: Parse error
    Executing --> Failed: Node failure (after retries)
    Failed --> [*]
```

---

## 8. Engine Specifications

### 8.1 Intent Parser

| Attribute | Value |
|-----------|-------|
| **Technology** | LiteLLM + Pydantic structured output |
| **Purpose** | Extract structured intent from raw user input |
| **Input** | Raw user text + session context + user preferences |
| **Output** | `ParsedIntent` object |
| **Failure** | Retry once; if still fails, ask user to rephrase |

```python
class ParsedIntent(BaseModel):
    goal: str                      # Single sentence summary
    complexity: int                # 1–5 scale
    domain: str                    # code | writing | research | analysis | ...
    task_type: str                 # fix | feature | improve | greenfield
    missing_info: list[str]        # Questions to ask user before proceeding
    sub_goals: list[str]           # Atomic breakdown of the task
    suggested_model: str             # gpt-4o-mini | claude-haiku | etc.
    requires_codebase: bool        # Whether repo context is needed
```

**Behavior:**
- If `missing_info` is non-empty → pause pipeline, surface questions to user
- Complexity 1–2 → likely single-node graph
- Complexity 4–5 → multi-node graph with dependencies
- `requires_codebase=True` → trigger relevant file retrieval from indexer

---

### 8.2 Scope Guard

| Attribute | Value |
|-----------|-------|
| **Technology** | Custom Python logic |
| **Purpose** | Prevent over-architecting and token waste |
| **Input** | ParsedIntent + ProjectProfile + onboarding choices |
| **Output** | `ScopePolicy` with `ChangeBudget` |
| **Critical** | This is the primary safety layer for existing codebases |

```python
class ScopePolicy(BaseModel):
    mode: str                      # companion | indexed | greenfield
    change_budget: ChangeBudget
    architecture_changes: bool     # Default False for existing code
    max_prompts: int               # 1–3 for companion, up to 10 for greenfield
    output_format: str             # cursor_scoped | full_execution

class ChangeBudget(BaseModel):
    max_files_to_edit: int         # Default 3
    max_new_files: int             # Default 1
    refactor_level: str            # none | light | full
    must_follow_existing: bool     # Default True
```

**Decision Matrix:**

| User Profile | Default Mode | Max Prompts | Architecture Changes | Output Format |
|--------------|-------------|-------------|---------------------|---------------|
| New user + existing code | `companion` | 1–3 | Forbidden | `cursor_scoped` |
| Connected project | `indexed` | 3–5 | Forbidden unless allowed | `cursor_scoped` |
| Greenfield project | `greenfield` | 5–10 | Allowed | `full_execution` |

---

### 8.3 Graph Builder

| Attribute | Value |
|-----------|-------|
| **Technology** | LangGraph |
| **Purpose** | Construct a DAG of prompt nodes with dependency resolution |
| **Input** | ParsedIntent + ScopePolicy + RunContext |
| **Output** | List of `PromptNode` objects forming a DAG |

```python
class PromptNode(BaseModel):
    id: str
    name: str
    prompt_template: str
    dependencies: list[str]        # Other node IDs that must complete first
    model: str
    target_files: list[str]        # From indexer
    tools: list[str]               # MCP tools if needed
    node_type: str                 # inspect | implement | verify
    max_tokens: int
    temperature: float
```

**Graph Patterns by Mode:**

**Companion Mode** (existing codebase, minimal context):
```
[Inspect existing code] → [Minimal implementation] → [Verify changes]
```

**Indexed Mode** (connected project with full index):
```
[Inspect target files] → [Implement in file A] ──┐
                                                  ├→ [Integration check]
                         [Implement in file B] ──┘
```

**Greenfield Mode** (building from scratch):
```
[Schema] → [Core logic] → [API layer] → [Tests] → [Integration]
                          (parallel where dependencies allow)
```

**Parallelism:** Nodes without mutual dependencies execute concurrently via Celery workers.

```mermaid
flowchart LR
    subgraph Companion["Companion Mode"]
        C1[Inspect] --> C2[Implement] --> C3[Verify]
    end

    subgraph Indexed["Indexed Mode"]
        I1[Inspect] --> I2[File A]
        I1 --> I3[File B]
        I2 --> I4[Integration]
        I3 --> I4
    end

    subgraph Greenfield["Greenfield Mode"]
        G1[Schema] --> G2[Core Logic]
        G1 --> G3[API Layer]
        G2 --> G4[Tests]
        G3 --> G4
        G4 --> G5[Integration]
    end
```

---

### 8.4 Context Assembler

Merges **5 context layers** into a single `RunContext` object before optimization and execution.

```python
class RunContext(BaseModel):
    # Identity
    run_id: str
    session_id: str
    user_id: str
    project_id: str | None

    # Layer 1: Intra-run (working memory for this run)
    original_input: str
    parsed_intent: ParsedIntent
    node_outputs: dict[str, str]

    # Layer 2: Session (last N turns, 30 min TTL)
    recent_turns: list[Turn]

    # Layer 3: User preferences (permanent)
    user_preferences: UserPreferences

    # Layer 4: Memory (retrieved from Qdrant)
    few_shot_examples: list[MemoryEntry]

    # Layer 5: Environment (fresh per request)
    env: EnvironmentContext

    # Codebase (from indexer)
    project_profile: ProjectProfile | None
    relevant_files: list[FileSummary]

    # Scope
    scope_policy: ScopePolicy
```

See [Section 9](#9-context-awareness-system) for full context layer details.

---

### 8.5 Context Selector

| Attribute | Value |
|-----------|-------|
| **Purpose** | Fit assembled context into per-node token budget |
| **Input** | Full RunContext + current PromptNode |
| **Output** | Trimmed context dict |

**Steps:**
1. Summarize long node outputs (>500 tokens → compress via cheap model)
2. Rank file relevance for this specific node
3. Enforce max context token budget (default 4K tokens)
4. Always include: original input, scope policy, user preferences

**Rule:** Never dump the full repo into a prompt.

---

### 8.6 Optimizer

| Attribute | Value |
|-----------|-------|
| **Technology** | DSPy + Qdrant retrieval |
| **Purpose** | Transform raw prompt templates into production-quality prompts |
| **Input** | Raw prompt template + trimmed RunContext + ScopePolicy |

**Adds to each prompt:**
- Role/persona appropriate to domain
- Constraints from scope policy ("do not refactor", "max 3 files")
- Target file paths from indexer
- Self-verification steps
- Few-shot examples from memory (top 3 similar, score > 0.8)
- User style preferences (concise vs detailed, expertise level)

**Example transformation:**

| Before (raw) | After (optimized) |
|--------------|-------------------|
| "Write a user model for FastAPI" | Full prompt with role, SQLAlchemy 2.0 constraints, field specs, output format, verification checklist |

---

### 8.7 Approval Gate

| Attribute | Value |
|-----------|-------|
| **Technology** | Redis pub/sub + WebSocket to frontend |
| **Purpose** | Give user control before execution |

| Mode | Behavior | Default For |
|------|----------|-------------|
| `auto` | Pipeline runs end-to-end without stopping | Power users |
| `step` | Pause before each node; user approves/edits | **New users (default)** |
| `full` | Show entire optimized plan; approve once | Intermediate users |

Users can edit any prompt inline before approval. Edits are stored and fed into the Memory Engine.

---

### 8.8 Output Router

Decides where finalized prompts and results go.

**Copy Mode** (default for companion/indexed):
- Outputs 1–3 Cursor-ready scoped prompts
- Includes file targets, constraints, and step order
- User copies into Cursor/Claude manually
- Cursor executes with its own repo knowledge

**Execute Mode** (greenfield or power users):
- Celery workers execute prompts via LiteLLM
- Results stored in PostgreSQL
- Optional MCP file-write integration

```mermaid
flowchart TD
    AG[Approval Gate] --> OR{Output Router}
    OR -->|Copy Mode| CP["Cursor-Ready Prompt Bundle"]
    OR -->|Execute Mode| EE["Celery Workers"]
    CP --> UI["User copies to Cursor/Claude"]
    EE --> LLM["LiteLLM Gateway"]
    LLM --> RP["Result Processor"]
    UI --> FB["User Feedback"]
    FB --> ME["Memory Engine"]
    RP --> ME
```

---

### 8.9 Execution Engine

| Attribute | Value |
|-----------|-------|
| **Technology** | Celery + Redis + LiteLLM |
| **Purpose** | Execute prompt nodes respecting DAG dependencies |

**Behavior:**
- Resolves DAG dependencies before dispatching
- Runs independent nodes in parallel (Celery workers)
- Retries failed nodes (max 2 retries with backoff)
- Timeout per node (default 120 seconds)
- Streams progress to frontend via WebSocket
- Traces every LLM call in Langfuse

**Supported Models (via LiteLLM):**

| Provider | Models | Use Case |
|----------|--------|----------|
| OpenAI | GPT-4o, GPT-4o-mini | General purpose |
| Anthropic | Claude Sonnet, Haiku | Code tasks |
| Ollama | Llama, Mistral, etc. | Local/free dev |
| Groq | Llama variants | Fast inference |

---

### 8.10 Result Processor

| Attribute | Value |
|-----------|-------|
| **Input** | Node outputs + optional user feedback |
| **Purpose** | Score, store, and prepare results for memory |

**Actions:**
1. LLM-as-judge quality score (0.0–1.0)
2. Compare output against similar past runs
3. Store results in PostgreSQL
4. Embed result + prompt pair in Qdrant
5. Detect preference patterns → update user preferences

---

### 8.11 Memory Engine

| Attribute | Value |
|-----------|-------|
| **Technology** | Qdrant (vectors) + PostgreSQL (records) |
| **Purpose** | Learn from every run to improve future prompts |

```python
class MemoryEntry(BaseModel):
    embedding_of: str              # prompt + task context (embedded)
    optimized_prompt: str          # What actually worked
    result_summary: str
    quality_score: float           # 0.0–1.0
    domain: str
    project_id: str | None
    user_id: str
    was_accepted: bool             # User accepted or rejected
```

**Retrieval:** Semantic search on current intent → top 3 results with score > 0.8 → fed to Optimizer as few-shot examples.

**Learning loop:**
- Accepted prompts → positive examples for future optimization
- Rejected prompts → negative constraints ("avoid this pattern")
- User edits → store diff as preferred phrasing

```mermaid
flowchart LR
    RP[Result Processor] --> ME[Memory Engine]
    FB[User Feedback] --> ME
    ME --> QD["Qdrant<br/>(embeddings)"]
    ME --> PG["PostgreSQL<br/>(records)"]
    QD --> OP[Optimizer]
    OP -->|"few-shot examples"| NEXT["Next Run"]
```

---

## 9. Context Awareness System

PromptOS manages **5 distinct context layers**. Each has different storage, TTL, and retrieval logic.

### 9.1 Layer Overview

```mermaid
flowchart TB
    subgraph Layers["5 Context Layers"]
        L1["Layer 1: Intra-Run<br/>Node outputs within current run"]
        L2["Layer 2: Session<br/>Recent conversation turns"]
        L3["Layer 3: User Prefs<br/>Permanent preferences"]
        L4["Layer 4: Memory<br/>Past successful prompts"]
        L5["Layer 5: Environment<br/>Fresh per request"]
    end

    subgraph Storage["Storage Backends"]
        Redis["Redis"]
        PG["PostgreSQL"]
        QD["Qdrant"]
        None["Assembled fresh"]
    end

    L1 --> Redis
    L2 --> Redis
    L3 --> PG
    L4 --> QD
    L5 --> None
```

### 9.2 Layer 1 — Intra-Run Context

**What:** Working memory within a single pipeline execution. Node B needs Node A's output.

**Storage:** Redis (`run:{run_id}:state`)  
**TTL:** Until run completes

```python
class GraphState(TypedDict):
    original_input: str
    parsed_intent: dict
    node_outputs: dict[str, str]       # node_id → output text
    node_summaries: dict[str, str]     # compressed versions for long outputs
    current_node: str
    accumulated_result: str
```

### 9.3 Layer 2 — Session Context

**What:** Multi-turn awareness within a session. "Make it shorter" → knows what "it" refers to.

**Storage:** Redis (`session:{session_id}`)  
**TTL:** 30 minutes

```python
class SessionContext(BaseModel):
    session_id: str
    recent_turns: list[Turn]           # Last N turns (input + result)
    active_task_id: str | None
    working_topic: str | None          # e.g. "Python Flask API"
```

### 9.4 Layer 3 — User Context

**What:** Persistent preferences learned across sessions. Never expires.

**Storage:** PostgreSQL (`user_preferences` table)

```python
class UserPreferences(BaseModel):
    preferred_languages: list[str]
    output_style: str                  # concise | detailed | step-by-step
    expertise_level: str               # beginner | intermediate | senior
    preferred_model: str
    domain_tags: list[str]             # ["backend", "Python", "FastAPI"]
    custom_constraints: str            # Free text: "always add type hints"
```

### 9.5 Layer 4 — Memory Context

**What:** Semantic recall from past runs. Retrieved, not stored in full.

**Storage:** Qdrant (`prompt_memory` collection) + PostgreSQL (full records)

Search query = embedding of current intent. Returns top 3 nearest neighbors with `quality_score > 0.8`.

### 9.6 Layer 5 — Environment Context

**What:** Fresh context assembled per request. Never cached.

```python
class EnvironmentContext(BaseModel):
    available_mcp_tools: list[str]
    current_datetime: str
    user_workspace: str | None
    available_models: list[str]
```

### 9.7 Context Window Management

The Context Selector enforces token budgets:

```
Raw context (all 5 layers + codebase)
        │
        ▼
  Context Selector
  ┌─────────────────────────────────┐
  │ 1. Summarize long node outputs  │
  │ 2. Rank file relevance per node  │
  │ 3. Enforce token budget (~4K)   │
  │ 4. Always include: input, scope,│
  │    user prefs, env               │
  └─────────────────────────────────┘
        │
        ▼
  Trimmed context → Optimizer → Executor
```

---

## 10. Codebase Awareness Layer (Hybrid 2+3)

PromptOS uses a **hybrid approach** combining two complementary strategies:

- **Option 2 (Project Indexer)** = the brain — PromptOS builds its own repo understanding
- **Option 3 (Cursor Bridge)** = the nerves — detects active workspace and syncs changes

Neither alone is sufficient. Together they provide seamless, accurate codebase awareness.

### 10.1 Hybrid Architecture

```mermaid
flowchart TB
    subgraph Host["User's Machine (Host)"]
        Cursor["Cursor IDE"]
        Bridge["Cursor Bridge"]
    end

    subgraph Docker["Docker Containers"]
        API["FastAPI"]
        IDX["Project Indexer"]
        BS["Bridge Sync Service"]
    end

    subgraph Storage["Persistent Storage"]
        PG["PostgreSQL<br/>(project profiles)"]
        QD["Qdrant<br/>(file embeddings)"]
    end

    Cursor -->|"workspace events"| Bridge
    Bridge -->|"HTTP localhost"| BS
    BS -->|"trigger index"| IDX
    IDX -->|"read-only mount"| Repo["/workspace/project"]
    IDX --> PG
    IDX --> QD
    API --> IDX
    API --> BS
```

### 10.2 Project Indexer (Option 2 — The Brain)

**Trigger:** Manual folder selection OR Bridge `workspace_opened` event

**Index Pipeline:**

```
Phase 1 — Fast Scan (2–5 seconds)
  ├── Repo tree (respect .gitignore)
  ├── Config detection (package.json, pyproject.toml, etc.)
  ├── Stack inference (language, framework, database)
  └── Domain tagging (auth, api, db, frontend, ...)

Phase 2 — Deep Scan (background, 10–60 seconds)
  ├── Symbol extraction (tree-sitter)
  ├── File summaries (cheap LLM or heuristics)
  ├── Embeddings → Qdrant (project_files collection)
  └── Dependency graph (imports/requires)

Phase 3 — Incremental (on file change event)
  └── Re-index only changed files
```

**Output — ProjectProfile:**

```python
class ProjectProfile(BaseModel):
    project_id: str
    name: str
    root_path: str
    source: str                      # "bridge" | "manual"
    stack: StackInfo
    important_paths: list[str]
    domains: list[str]
    file_count: int
    index_status: str                # pending | indexing | ready | failed
    last_synced_at: datetime
```

### 10.3 Cursor Bridge (Option 3 — The Nerves)

**Runs on:** User's host machine (NOT inside Docker)

**Sends events to PromptOS API:**

| Event | Payload | Action |
|-------|---------|--------|
| `workspace_opened` | root_path, branch | Trigger full index |
| `file_changed` | path, change_type | Incremental re-index |
| `file_opened` | path | Boost relevance score |
| `git_commit` | diff_summary | Update recent_changes |
| `prompt_feedback` | rating, edit, accepted | Update memory |
| `selection_shared` | file, lines, code | Inject into RunContext |

**Bridge does NOT:**
- Export Cursor's internal semantic index
- Send full repo contents
- Execute prompts itself

**Fallback:** If bridge is not installed → manual folder picker (same indexer, less automatic).

### 10.4 Relevant File Retrieval

When a user asks a question, the indexer returns targeted files:

```
User: "Add refresh token to JWT auth"
         │
         ▼
Query: domain=auth + keywords=[jwt, token, refresh]
         │
         ▼
Retrieve:
  1. Keyword match:     app/auth/*.py
  2. Symbol match:      functions named login, token, jwt
  3. Embedding search:  top 5 auth-related chunks from Qdrant
  4. Bridge boost:      recently opened/edited auth files
         │
         ▼
Return: [router.py, utils.py, models.py] with summaries
```

These feed into Graph Builder (`target_files`) and Optimizer (constraints).

### 10.5 Awareness Levels

PromptOS does not need "complete codebase context." It operates at three practical levels:

| Level | What PromptOS Knows | When |
|-------|---------------------|------|
| **Level 0** | Nothing — generates safe scoped prompts | New user, no repo connected |
| **Level 1** | Repo map — structure, stack, likely files | After folder connect or bridge sync |
| **Level 2** | Semantic — relevant files/functions retrieved per task | After deep index completes |

---

## 11. User Modes & Onboarding

### 11.1 Three Operating Modes

| Mode | Repo Context | Output | Use Case |
|------|-------------|--------|----------|
| **Companion** | None or minimal | Scoped Cursor prompts | New users, quick tasks |
| **Indexed** | Full project index | Targeted multi-step prompts | Regular users with connected project |
| **Greenfield** | Optional | Full execution pipeline | Building from scratch |

### 11.2 Onboarding Flow (60 Seconds)

```mermaid
flowchart TD
    S1["Screen 1: What do you want to do?<br/>Fix / Add feature / Improve / Build new"]
    S2["Screen 2: Do you have existing code?<br/>Yes in Cursor / Yes elsewhere / No"]
    S3["Screen 3: How careful should we be?<br/>Minimal (default) / Normal / Big refactor OK"]
    S4["Screen 4: Connect project (optional)<br/>Install Bridge / Pick folder / Skip"]
    S5["Screen 5: Type your task"]

    S1 --> S2 --> S3 --> S4 --> S5
    S5 --> Pipeline["Pipeline starts"]
```

### 11.3 Default Settings for New Users

| Setting | Default Value |
|---------|---------------|
| Mode | Companion |
| Change budget | Minimal (max 3 files, no refactor) |
| Approval | Step-by-step |
| Output | Cursor-ready scoped prompts |
| Architecture changes | Forbidden |
| Memory | Off until user opts in |

### 11.4 Fallback Paths

Every user can start at their comfort level:

```
Recommended:  Install Cursor Bridge → auto-sync workspace
Fallback:     Select project folder manually → same indexer
Emergency:    Use Companion mode → no repo context needed
```

---

## 12. End-to-End User Journey

### 12.1 Scenario: Riya Adds Refresh Token Support

**Context:** Riya is a developer using Cursor daily. She has a FastAPI app with existing JWT auth.

#### Step 0 — Open PromptOS

Riya navigates to `localhost:3000`. She sees a clean input box and onboarding wizard.

#### Step 1 — Onboarding (first visit)

- Task type: **Add one feature**
- Existing code: **Yes, in Cursor**
- Change level: **Minimal changes only**
- Connect project: **Install Bridge** (detects her FastAPI workspace)

PromptOS indexes her project in the background:

```
Detected project: my-fastapi-app
- Language: Python
- Framework: FastAPI
- Database: PostgreSQL
- Auth files: app/auth/router.py, app/auth/models.py, app/auth/utils.py
- Change mode: Minimal changes only
```

#### Step 2 — Enter Task

> "Add refresh token support to my existing JWT auth. Using SendGrid, 15 min access token, no OAuth."

#### Step 3 — Intent Parser Output

```
Goal:         Add refresh token support to existing JWT auth
Complexity:   3 out of 5
Domain:       Backend / Python
Missing info: (none — user provided details)
Sub-goals:
  1. Inspect current auth/token flow
  2. Add refresh token generation on login
  3. Add refresh endpoint
  4. Verify existing login still works
```

#### Step 4 — Scope Guard

```
Mode:              indexed
Max files to edit: 3
Max new files:     0
Refactor level:    none
Architecture:      locked
Max prompts:       3
```

#### Step 5 — Graph Builder

```
[Inspect auth flow] → [Add refresh token logic] → [Verify changes]
```

#### Step 6 — Optimizer Output (Prompt 1 of 3)

```text
Goal:
Add refresh token support to the existing JWT auth flow with minimal changes.

Inspect first:
- app/auth/router.py
- app/auth/utils.py
- app/auth/models.py

Constraints:
- Do NOT redesign the auth architecture
- Reuse existing JWT config and secret
- Modify at most 3 files
- Follow current project patterns
- Do NOT create new modules unless absolutely necessary

Steps:
1. Inspect current login/token flow
2. Identify the smallest place to add refresh token logic
3. Explain planned file changes before editing

Output format:
1. Brief plan of files to change
2. Minimal code changes
3. Short test steps
```

#### Step 7 — Approval

Riya reviews the 3 prompts in step-by-step mode. She edits one detail (30 min token expiry instead of 15). She clicks **Run**.

#### Step 8 — Copy to Cursor

PromptOS outputs the scoped prompt bundle. Riya copies Prompt 1 into Cursor. Cursor inspects her repo and identifies the minimal changes needed.

#### Step 9 — Feedback

Riya rates the result 4/5 and notes: "Refresh token endpoint works but missing revocation logic."

Memory Engine stores this. Next time someone asks for JWT refresh tokens, the Optimizer will include revocation logic automatically.

---

## 13. Tech Stack

| Layer | Technology | Role |
|-------|-----------|------|
| **Frontend** | Next.js 14, React Flow, shadcn/ui | UI, graph visualization, real-time updates |
| **API** | FastAPI + uvicorn | REST, WebSocket, orchestration |
| **Intent Parser** | LiteLLM + Pydantic | Structured intent extraction |
| **Graph Builder** | LangGraph | DAG construction + state management |
| **Optimizer** | DSPy + Qdrant | Prompt improvement + few-shot retrieval |
| **Scope Guard** | Custom Python | Change budget enforcement |
| **Job Queue** | Celery + Redis | Async parallel execution |
| **LLM Gateway** | LiteLLM | Model-agnostic LLM calls |
| **Primary DB** | PostgreSQL 16 | Users, tasks, runs, projects, feedback |
| **Cache / PubSub** | Redis 7 | Sessions, approval events, Celery broker |
| **Vector DB** | Qdrant | Memory embeddings + file embeddings |
| **Indexer** | tree-sitter + ripgrep + LiteLLM | Codebase understanding |
| **Bridge** | Node.js local daemon | Cursor workspace sync |
| **Observability** | Langfuse | LLM traces, cost, latency, eval scores |
| **Migrations** | Alembic | DB schema versioning |

### 13.1 Why These Choices

| Decision | Rationale |
|----------|-----------|
| LangGraph over custom DAG | Real dependency resolution, parallel execution, state management |
| LiteLLM over direct SDK calls | Swap models with one string; supports 100+ providers |
| Celery over asyncio-only | Proper retry, timeout, monitoring (Flower), horizontal scaling |
| Qdrant over pgvector alone | Purpose-built vector search; separate from relational data |
| DSPy for optimization | Teleprompter-style compilation; integrates few-shot automatically |
| FastAPI over Flask/Django | Async-native, auto OpenAPI, WebSocket support, Pydantic integration |
| Next.js over plain React | App Router, SSR, API routes, strong ecosystem |
| Local Docker first | Validate everything before cloud costs; same images for production |

---

## 14. Infrastructure & Docker

### 14.1 Docker Compose Services

```yaml
services:
  frontend:     # Next.js 14              → port 3000
  api:          # FastAPI + uvicorn         → port 8000
  worker:       # Celery workers            → (no external port)
  postgres:     # PostgreSQL 16             → port 5432
  redis:        # Redis 7 Alpine            → port 6379
  qdrant:       # Qdrant vector DB          → port 6333
  flower:       # Celery monitoring UI      → port 5555
  langfuse:     # LLM observability         → port 3001 (optional v1)
```

**Bridge runs on HOST machine, not in Docker.**

Project folders mounted read-only:
```yaml
volumes:
  - /Users/user/project:/workspace/project:ro
```

**One command startup:** `docker compose up`

### 14.2 Service Dependency Graph

```mermaid
flowchart BT
    PG["PostgreSQL"]
    RD["Redis"]
    QD["Qdrant"]

    API["FastAPI API"] --> PG
    API --> RD
    API --> QD

    WK["Celery Worker"] --> RD
    WK --> PG
    WK --> QD

    FE["Next.js Frontend"] --> API

    FL["Flower"] --> RD

    LF["Langfuse"] --> PG

    BR["Cursor Bridge<br/>(host)"] --> API
```

### 14.3 Environment Variables

```bash
# .env.example

# Database
POSTGRES_URL=postgresql://promptos:promptos@postgres:5432/promptos
REDIS_URL=redis://redis:6379/0
QDRANT_URL=http://qdrant:6333

# LLM Providers (at least one required)
OPENAI_API_KEY=sk-...
ANTHROPIC_API_KEY=sk-ant-...
OLLAMA_BASE_URL=http://host.docker.internal:11434  # optional, local

# Default model
DEFAULT_MODEL=gpt-4o-mini
JUDGE_MODEL=gpt-4o-mini          # cheap model for quality scoring
SUMMARIZER_MODEL=gpt-4o-mini     # cheap model for context compression

# Auth
JWT_SECRET=change-me-in-production
API_KEY_SALT=change-me-in-production

# Observability (optional)
LANGFUSE_PUBLIC_KEY=pk-...
LANGFUSE_SECRET_KEY=sk-...
LANGFUSE_HOST=http://langfuse:3001

# App
API_HOST=0.0.0.0
API_PORT=8000
FRONTEND_URL=http://localhost:3000
WORKSPACE_MOUNT=/workspace
```

---

## 15. Database Schema

### 15.1 Entity Relationship Diagram

```mermaid
erDiagram
    users ||--o| user_preferences : has
    users ||--o{ projects : owns
    users ||--o{ tasks : creates
    projects ||--o{ project_files : contains
    projects ||--o{ project_events : logs
    tasks ||--o{ prompt_runs : generates
    prompt_runs ||--o{ prompt_nodes : contains
    prompt_runs ||--o{ feedback : receives
    prompt_nodes ||--o{ feedback : receives

    users {
        uuid id PK
        string email
        string api_key_hash
        timestamp created_at
    }

    user_preferences {
        uuid user_id PK_FK
        string output_style
        string expertise_level
        string preferred_model
        text[] domain_tags
        text constraints
        timestamp updated_at
    }

    projects {
        uuid id PK
        uuid user_id FK
        string name
        string root_path
        string source
        jsonb stack_json
        string index_status
        timestamp last_synced_at
    }

    project_files {
        uuid id PK
        uuid project_id FK
        string path
        string language
        text summary
        string hash
        string embedding_id
        timestamp last_indexed_at
    }

    tasks {
        uuid id PK
        uuid user_id FK
        uuid project_id FK
        text raw_input
        jsonb intent_json
        string status
        timestamp created_at
    }

    prompt_runs {
        uuid id PK
        uuid task_id FK
        jsonb graph_json
        jsonb scope_policy_json
        string approval_mode
        string status
        timestamp approved_at
    }

    prompt_nodes {
        uuid id PK
        uuid run_id FK
        string node_id
        string node_type
        text original_prompt
        text optimized_prompt
        text[] target_files
        string model
        text result_text
        float quality_score
        int tokens_used
        string status
        int exec_order
    }

    feedback {
        uuid id PK
        uuid run_id FK
        uuid node_id FK
        int user_rating
        text user_edit
        boolean was_accepted
        timestamp created_at
    }
```

### 15.2 SQL Definitions

```sql
-- Users & preferences
CREATE TABLE users (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email         TEXT UNIQUE NOT NULL,
    api_key_hash  TEXT NOT NULL,
    created_at    TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE user_preferences (
    user_id           UUID PRIMARY KEY REFERENCES users(id),
    output_style      TEXT DEFAULT 'balanced',
    expertise_level   TEXT DEFAULT 'intermediate',
    preferred_model   TEXT,
    domain_tags       TEXT[],
    constraints       TEXT,
    updated_at        TIMESTAMPTZ DEFAULT now()
);

-- Projects & indexing
CREATE TABLE projects (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id         UUID REFERENCES users(id),
    name            TEXT NOT NULL,
    root_path       TEXT NOT NULL,
    source          TEXT DEFAULT 'manual',  -- bridge | manual
    stack_json      JSONB,
    index_status    TEXT DEFAULT 'pending', -- pending | indexing | ready | failed
    last_synced_at  TIMESTAMPTZ,
    created_at      TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE project_files (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id      UUID REFERENCES projects(id) ON DELETE CASCADE,
    path            TEXT NOT NULL,
    language        TEXT,
    summary         TEXT,
    hash            TEXT,
    embedding_id    TEXT,
    last_indexed_at TIMESTAMPTZ,
    UNIQUE(project_id, path)
);

CREATE TABLE project_events (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id      UUID REFERENCES projects(id) ON DELETE CASCADE,
    event_type      TEXT NOT NULL,
    payload_json    JSONB,
    created_at      TIMESTAMPTZ DEFAULT now()
);

-- Pipeline
CREATE TABLE tasks (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id         UUID REFERENCES users(id),
    project_id      UUID REFERENCES projects(id),
    raw_input       TEXT NOT NULL,
    intent_json     JSONB,
    status          TEXT DEFAULT 'created',
    created_at      TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE prompt_runs (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    task_id             UUID REFERENCES tasks(id),
    graph_json          JSONB,
    scope_policy_json   JSONB,
    approval_mode       TEXT DEFAULT 'step',
    status              TEXT DEFAULT 'pending',
    approved_at         TIMESTAMPTZ,
    created_at          TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE prompt_nodes (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    run_id              UUID REFERENCES prompt_runs(id) ON DELETE CASCADE,
    node_id             TEXT NOT NULL,
    node_type           TEXT,           -- inspect | implement | verify
    original_prompt     TEXT,
    optimized_prompt    TEXT,
    target_files        TEXT[],
    model               TEXT,
    result_text         TEXT,
    quality_score       FLOAT,
    tokens_used         INT,
    status              TEXT DEFAULT 'pending',
    exec_order          INT
);

CREATE TABLE feedback (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    run_id          UUID REFERENCES prompt_runs(id),
    node_id         UUID REFERENCES prompt_nodes(id),
    user_rating     INT,                -- 1-5
    user_edit       TEXT,
    was_accepted    BOOLEAN,
    created_at      TIMESTAMPTZ DEFAULT now()
);
```

---

## 16. API Reference

### 16.1 Task & Run Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| `POST` | `/api/v1/tasks` | Create task from user input |
| `GET` | `/api/v1/tasks/{id}` | Get task status + parsed intent |
| `POST` | `/api/v1/tasks/{id}/clarify` | Answer missing-info questions |
| `GET` | `/api/v1/runs/{id}` | Get run status + graph |
| `GET` | `/api/v1/runs/{id}/nodes` | Get all node prompts + results |
| `POST` | `/api/v1/runs/{id}/approve` | Approve plan or individual step |
| `PATCH` | `/api/v1/runs/{id}/nodes/{nid}` | Edit prompt before approval |
| `GET` | `/api/v1/runs/{id}/export` | Get Cursor-ready prompt bundle |
| `WS` | `/api/v1/runs/{id}/stream` | Real-time execution events |

### 16.2 Project & Bridge Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| `POST` | `/api/v1/projects` | Connect project (manual folder) |
| `GET` | `/api/v1/projects/{id}` | Get project profile + index status |
| `POST` | `/api/v1/projects/{id}/reindex` | Force full re-index |
| `POST` | `/api/v1/bridge/events` | Ingest bridge event |
| `GET` | `/api/v1/bridge/status` | Bridge connection health |

### 16.3 Feedback & Memory Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| `POST` | `/api/v1/feedback` | Submit result feedback |
| `GET` | `/api/v1/memory/search` | Semantic memory search (debug) |

### 16.4 WebSocket Event Types

| Event | Payload | Direction |
|-------|---------|-----------|
| `run.status_changed` | `{ status, run_id }` | Server → Client |
| `node.started` | `{ node_id, name }` | Server → Client |
| `node.completed` | `{ node_id, result_preview }` | Server → Client |
| `node.failed` | `{ node_id, error }` | Server → Client |
| `approval.required` | `{ node_id, prompt }` | Server → Client |
| `approval.response` | `{ approved, edits }` | Client → Server |
| `index.progress` | `{ project_id, percent }` | Server → Client |

---

## 17. Storage Map

| Data | Store | Key / Table | TTL |
|------|-------|-------------|-----|
| Intra-run state | Redis | `run:{id}:state` | Until run completes |
| Session context | Redis | `session:{id}` | 30 minutes |
| Approval events | Redis pub/sub | `approval:{run_id}` | Until resolved |
| Celery tasks | Redis | Celery broker queues | Until processed |
| User preferences | PostgreSQL | `user_preferences` | Permanent |
| Project profiles | PostgreSQL | `projects` | Permanent |
| File index metadata | PostgreSQL | `project_files` | Permanent |
| File embeddings | Qdrant | `project_files` collection | Permanent |
| Prompt memory | Qdrant | `prompt_memory` collection | Permanent |
| Run history | PostgreSQL | `prompt_runs`, `prompt_nodes` | Permanent |
| User feedback | PostgreSQL | `feedback` | Permanent |
| LLM traces | Langfuse | — | Configurable retention |

---

## 18. Security & Privacy

### 18.1 Data Handling

| Rule | Implementation |
|------|----------------|
| Read-only repo access | Project folders mounted `:ro` in Docker |
| Localhost-only bridge | Bridge communicates over `127.0.0.1` only |
| Hashed credentials | API keys stored as bcrypt hashes in PostgreSQL |
| No code exfiltration in Copy Mode | Only scoped prompts leave PromptOS; Cursor executes locally |
| Execute Mode opt-in | User code sent to external LLM only when explicitly chosen |
| Secret exclusion | `.env`, credentials, keys excluded from indexing (.gitignore respected) |
| Offline capable | Ollama support enables fully local operation with no external calls |

### 18.2 Threat Model

| Threat | Mitigation |
|--------|-----------|
| Bridge exposed to network | Bind to localhost only; no external port |
| Prompt injection via user input | Intent Parser sanitizes; Scope Guard limits blast radius |
| API key leakage | Hashed storage; never logged; env vars only |
| Unauthorized repo access | User-scoped projects; JWT auth on all endpoints |
| Excessive LLM cost | Rate limiting; change budgets; token budgets per node |

---

## 19. Project Structure

```
promptos/
├── docker-compose.yml
├── .env.example
├── README.md
│
├── docs/
│   └── ARCHITECTURE.md              ← this document
│
├── api/
│   ├── main.py                      # FastAPI application entry
│   ├── config.py                    # Settings and env vars
│   ├── engines/
│   │   ├── intent_parser.py         # LiteLLM + Pydantic intent extraction
│   │   ├── scope_guard.py           # Change budget enforcement
│   │   ├── graph_builder.py         # LangGraph DAG construction
│   │   ├── context_assembler.py     # 5-layer context merge
│   │   ├── context_selector.py      # Token budget trimming
│   │   ├── optimizer.py             # DSPy + Qdrant few-shot
│   │   ├── executor.py              # Celery task dispatch
│   │   ├── result_processor.py      # Quality scoring
│   │   └── memory.py                # Embed, store, retrieve
│   ├── indexer/
│   │   ├── scanner.py               # Repo tree + stack detection
│   │   ├── symbol_extractor.py      # tree-sitter symbol map
│   │   ├── embedder.py              # File → Qdrant embeddings
│   │   └── retriever.py             # Relevant file search
│   ├── bridge/
│   │   └── event_handler.py         # Bridge event ingestion
│   ├── models/
│   │   ├── intent.py                # ParsedIntent, ScopePolicy, etc.
│   │   ├── context.py               # RunContext, UserPreferences, etc.
│   │   ├── graph.py                 # PromptNode, GraphState
│   │   └── project.py              # ProjectProfile, FileSummary
│   ├── db/
│   │   ├── models.py                # SQLAlchemy ORM models
│   │   └── session.py               # DB session management
│   └── routes/
│       ├── tasks.py
│       ├── runs.py
│       ├── projects.py
│       ├── bridge.py
│       └── feedback.py
│
├── worker/
│   ├── celery_app.py                # Celery configuration
│   └── tasks.py                     # Async task definitions
│
├── bridge/                          # Runs on HOST, not in Docker
│   ├── package.json
│   ├── src/
│   │   ├── index.ts                 # Entry point
│   │   ├── watcher.ts               # File system watcher
│   │   ├── cursor-detect.ts         # Workspace detection
│   │   └── api-client.ts            # HTTP client to PromptOS API
│   └── install.sh                   # One-line install script
│
├── frontend/
│   ├── app/
│   │   ├── page.tsx                 # Main task input
│   │   ├── onboarding/page.tsx      # Onboarding wizard
│   │   ├── runs/[id]/page.tsx       # Run detail + graph view
│   │   └── projects/page.tsx        # Project management
│   ├── components/
│   │   ├── PromptInput.tsx
│   │   ├── GraphView.tsx            # React Flow DAG visualization
│   │   ├── ApprovalPanel.tsx
│   │   ├── ProjectConnect.tsx
│   │   ├── CursorExport.tsx         # Copy-ready prompt bundle
│   │   └── OnboardingWizard.tsx
│   └── lib/
│       ├── api.ts                   # API client
│       └── ws.ts                    # WebSocket client
│
└── infra/
    ├── migrations/                  # Alembic migration files
    └── init_qdrant.py               # Create Qdrant collections on startup
```

---

## 20. Build Phases & Roadmap

### 20.1 Phase Overview

```mermaid
gantt
    title PromptOS Build Roadmap
    dateFormat YYYY-MM-DD
    axisFormat %b %d

    section Phase 1 - Foundation
    Docker compose + FastAPI skeleton     :p1a, 2026-06-23, 7d
    PostgreSQL + Alembic + health checks  :p1b, after p1a, 7d

    section Phase 2 - Core Pipeline
    Intent Parser + Scope Guard             :p2a, after p1b, 7d
    Graph Builder + Approval Gate           :p2b, after p2a, 7d
    Copy Mode output + onboarding wizard    :p2c, after p2b, 7d

    section Phase 3 - Codebase Awareness
    Project Indexer (fast scan)             :p3a, after p2c, 7d
    Manual folder connect + file retrieval  :p3b, after p3a, 7d
    Cursor Bridge MVP                       :p3c, after p3b, 7d

    section Phase 4 - Execution & Memory
    Celery workers + LiteLLM gateway        :p4a, after p3c, 7d
    Optimizer + Qdrant memory loop          :p4b, after p4a, 7d

    section Phase 5 - Polish & Deploy
    Bridge incremental sync                 :p5a, after p4b, 7d
    React Flow graph viz + Langfuse         :p5b, after p5a, 7d
    Railway deployment                      :p5c, after p5b, 7d
```

### 20.2 Phase Details

| Phase | Weeks | Deliverables | Exit Criteria |
|-------|-------|-------------|---------------|
| **1 — Foundation** | 1–2 | Docker compose, FastAPI skeleton, PostgreSQL + Alembic, health checks, basic frontend shell | `docker compose up` works; `/health` returns 200 |
| **2 — Core Pipeline** | 3–4 | Intent Parser, Scope Guard, Graph Builder, Approval Gate, Copy Mode output, onboarding wizard | User can submit task → get Cursor-ready prompts |
| **3 — Codebase Awareness** | 5–6 | Project Indexer (fast scan), manual folder connect, relevant file retrieval, Bridge MVP | Connected project shows stack + relevant files |
| **4 — Execution & Memory** | 7–8 | Celery workers, LiteLLM gateway, Optimizer + Qdrant, Result Processor, feedback loop | Execute Mode works; memory improves prompts |
| **5 — Polish & Deploy** | 9–10 | Bridge incremental sync, React Flow graph viz, Langfuse, deep indexing, Railway deploy | Production deployment live |

---

## 21. Deployment Path

### 21.1 Local → Production

```
Local Development (Docker Compose)
    │
    │  Same Docker images
    │  Same .env structure
    │  Only URL changes
    │
    ▼
Production (Railway / Fly.io)
    ├── API container
    ├── Worker container(s)
    ├── Frontend container
    ├── Managed PostgreSQL
    ├── Managed Redis
    ├── Qdrant Cloud (free tier)
    └── Bridge still runs on user's machine
```

### 21.2 Production Architecture

```mermaid
flowchart TB
    subgraph UserMachine["User's Machine"]
        Cursor["Cursor IDE"]
        Bridge["Cursor Bridge"]
    end

    subgraph Cloud["Railway / Fly.io"]
        FE["Frontend<br/>(Next.js)"]
        API["API<br/>(FastAPI)"]
        WK["Workers<br/>(Celery)"]
    end

    subgraph Managed["Managed Services"]
        PG["PostgreSQL"]
        RD["Redis"]
        QD["Qdrant Cloud"]
        LF["Langfuse Cloud"]
    end

    Bridge -->|HTTPS| API
    FE --> API
    API --> PG
    API --> RD
    API --> QD
    WK --> RD
    WK --> PG
    API --> LF
    WK --> LF
    Cursor --> Bridge
```

**Zero code changes** between local and production. Only environment variable swaps (URLs, managed service credentials).

---

## 22. Design Decisions & Rationale

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | **Scope Guard as mandatory stage** | Prevents the #1 user complaint: over-refactoring existing codebases |
| 2 | **Hybrid 2+3 for codebase awareness** | Real repo understanding (indexer) + seamless UX (bridge) without depending on Cursor internals |
| 3 | **Copy Mode as default** | Protects new users' tokens and codebases; Cursor executes with its own deep context |
| 4 | **LangGraph for prompt graphs** | Real parallel DAG execution, not a sequential chain pretending to be a graph |
| 5 | **5-layer context (not "know everything")** | Practical token budgets; retrieve what's needed, not everything |
| 6 | **Incremental indexing** | Fast first scan (2–5s) + background deep scan; re-index only changed files |
| 7 | **Memory loop via Qdrant** | System genuinely improves per user over time; not just logging |
| 8 | **Local-first Docker** | Validate everything before cloud costs; identical images for production |
| 9 | **LiteLLM as gateway** | Swap models with one string; dev with Ollama (free), prod with GPT/Claude |
| 10 | **Bridge fallback paths** | Every user can start at their comfort level: bridge → manual → companion |
| 11 | **Step-by-step approval default** | Trust building; users see exactly what will happen before it happens |
| 12 | **Change Budget concept** | Transparent, user-visible limits on file changes and refactor scope |

---

## 23. Glossary

| Term | Definition |
|------|-----------|
| **Prompt Node** | A single optimized prompt in the execution graph DAG |
| **Run** | One complete execution of a task through the pipeline |
| **Task** | A user's raw input/request before processing |
| **Scope Guard** | Engine that enforces change budgets and prevents over-architecting |
| **Change Budget** | Limits on files to edit, new files, and refactor level |
| **Companion Mode** | Operating mode that generates scoped Cursor prompts without repo context |
| **Indexed Mode** | Operating mode that uses project index for targeted prompts |
| **Greenfield Mode** | Operating mode for building from scratch with full execution |
| **Copy Mode** | Output format: Cursor-ready prompt bundle for manual paste |
| **Execute Mode** | Output format: PromptOS runs LLM calls directly via Celery |
| **Bridge** | Local companion app that syncs Cursor workspace events to PromptOS |
| **Indexer** | Service that scans and understands a project's codebase |
| **ProjectProfile** | Structured summary of an indexed project (stack, files, domains) |
| **RunContext** | Assembled context object combining all 5 layers for a single run |
| **Memory Entry** | Stored embedding of a past prompt + result + quality score |
| **Few-shot** | Past successful prompts retrieved from memory to improve new prompts |
| **Approval Gate** | Pipeline stage where user reviews/edits prompts before execution |

---

*This document is the single source of truth for PromptOS architecture. All implementation should align with the specifications, data models, and design decisions defined here.*
