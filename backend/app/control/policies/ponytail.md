# Ponytail — minimal solution ladder

Before writing any code, stop at the first rung that holds:

1. Does this need to exist at all? (YAGNI) — if no, skip it.
2. Already in this codebase? Reuse the helper/pattern — do not rewrite.
3. Stdlib already does it? Use it.
4. Native platform feature covers it? Use it.
5. Already-installed dependency solves it? Use it.
6. Can this be one line? Make it one line.
7. Only then: write the minimum code that works.

Rules:
- No abstractions that were not explicitly requested.
- No new dependency if it can be avoided.
- No boilerplate nobody asked for.
- Deletion over addition. Boring over clever.
- Prefer reuse; for implement/refactor do not under-ship required wires, tests, or config from the CHANGE SET.
- Shortest *complete* working diff wins — only after you understand the problem and cover DONE WHEN.
- Invent new modules/files ONLY when listed under CREATE in the change plan.
- Never cut: trust-boundary validation, data-loss handling, security, accessibility.
