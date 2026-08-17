# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

Primary users are software engineers and developers — both solo builders and members of engineering teams. They open Kontxt when they need grounded answers or better prompts about a codebase and related work context, alone or with shared project indexing.

## Product Purpose

Kontxt.dev helps developers gather and apply project context so AI-assisted work does not start from zero. In the product app they connect sources (repos, desktop agent, work tools such as Jira), index projects, and use Chat and Enhance flows that ground replies in that indexed context. Success means faster, more accurate scoping and prompting with citations into real project material — not generic chat.

## Positioning

Open (not user-confirmed in init): the strongest shipped differentiator visible in the product is **project-grounded chat / prompt enhancement over indexed code and connected work context**, optionally with a **local desktop agent** for machine-local repos. Marketing copy also describes broader “prompt orchestration” and multi-source memory; treat ambitious connector and savings claims as aspirational unless evidenced in UI.

## Operating Context

- Web product app (`frontend/`): auth, dashboard, projects, connections, chat / enhance, sessions, settings.
- Backend API and indexing services (`backend/`).
- Optional desktop agent (`agent/`) paired from the web app for local repository indexing.
- Marketing site is separate (`marketingUrl` / separate web repo); this monorepo’s frontend is the **product app**, not the marketing site.
- Engineers typically work alongside Cursor/Claude/GPT and issue trackers; Kontxt is the context layer between those tools and the codebase.

## Capabilities and Constraints

Confirmed in product:

- Account auth (login / signup), early-access terms.
- Project indexing (GitHub and/or local via agent).
- Connectors including GitHub and Jira (and related sync/health surfaces).
- Chat and “Enhance prompt” modes scoped to a selected project.
- Dashboard views for agent status, index readiness, Jira/work sync health.

Constraints / undecided:

- Product is early access; features may change.
- Do not invent customers, case studies, pricing, SLAs, or “70% token savings” as proven facts in UI unless the user supplies evidence.
- Exact multi-tenant / team-sharing model beyond “solo and team engineers use the same product” is not fully specified for design purposes.

## Brand Commitments

- Product name: **Kontxt.dev** (user-confirmed).
- Tagline in product config: “Nothing starts from zero.”
- Contact: `contact@kontxt.co.in`; marketing: `https://www.kontxt.co.in`.
- Visual system is **not** defined here; keep brand name and product identity consistent. Indigo product chrome exists in the current app but is a design-system detail for DESIGN.md / document flows, not a PRODUCT.md mandate beyond name.

## Evidence on Hand

- Product copy and terms: `frontend/config/site.ts`
- App routes and UX: `frontend/app/app/*`, shell and chat surfaces
- Repo overview: `README.md` (still uses legacy “Prism” naming in places; user-facing brand is Kontxt.dev)
- Desktop agent: `agent/README.md`

Absent and must not be fabricated: paid testimonials, named enterprise customers, published benchmarks, formal pricing tables.

## Product Principles

1. **Engineers first** — optimize for solo and team developers finishing real coding jobs, not generic consumer AI chat.
2. **Grounded over generic** — prefer answers and prompts tied to indexed project context and citations.
3. **Honest early access** — do not overclaim connectors, savings, or proof the product cannot show.
4. **Operate-mode clarity** — product UI favors scanability and task completion; brand expression stays precise, not theatrical.
5. **Preserve Kontxt.dev identity** — name and tagline stay consistent across product surfaces.
