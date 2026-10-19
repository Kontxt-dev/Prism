---
name: prism-build
description: >
  How to make a code change that is correct, minimal and verified in a
  Prism-indexed repository: read the ticket as the spec, locate code through
  Prism's index instead of grepping and reading whole files, fix root causes,
  take the smallest solution that works, and prove it before reporting. Use for
  any task that writes, edits, fixes, refactors or reviews code — features,
  bug fixes, "make X do Y", ticket keys like PAY-123. Not for questions that
  change no code.
license: MIT
metadata:
  credits: "Solution ladder and 'lazy, not negligent' rules adapted from ponytail (MIT, github.com/DietrichGebert/ponytail)."
---

# prism-build

A solid change does what the ticket asks, touches only what it must, breaks
nothing that depended on the old behaviour, and has been run. Small diffs are
a result of understanding the problem, never a substitute for it.

Work through five steps. Skip none; each one is short when the change is small.

**Small change** (one file, a few lines, the location is obvious from the
request or one lookup): locate with one Prism call, make the edit, run that
package's existing tests once, report in two lines. No new test file, no
`remember`, no re-reading files you already have. Everything below still
applies the moment the change grows past that.

## 1. Spec — what exactly is being asked

- A ticket in context (injected at session start, or named in the prompt) is the
  spec. If one is named but not loaded, call `mcp__prism__ticket`.
- Requirements say what to build. Constraints and "out of scope" say what not to
  touch. Treat both as binding.
- Open questions or a contradiction between ticket and prompt: if a sensible
  default exists, take it and state it in one line. Ask only when every default
  could be wrong in a way that is costly to undo.

## 2. Locate — read the code the change touches, cheaply

Prefer Prism's index over grep-then-read. It is faster and returns less noise:

1. `mcp__prism__outline(file)` — what a file contains, without its bodies.
2. `mcp__prism__symbol(name)` — one definition's current source, with line numbers.
3. `mcp__prism__references(name)` — callers, callees and the tests that cover it.

Fall back to Grep/Read when a tool returns nothing: unindexed file, dynamic
dispatch, config, templates.

**Runtime failures** ("not able to X", 5xx, timeouts, "why did this fail"): call
`mcp__prism__logs(query)` first (or use RUNTIME EVIDENCE already injected). Lead
with the live/memory log cause, then open only the file/path the card points at
via `symbol`/Read. Shell/DB probes are fallback when logs are empty — not a
substitute when cards are present. Do not answer as a catalog of every
validation branch. For a diagnosis-only ask, do **not** copy the project, start
a local server, or re-trigger the error — that burns tokens without changing the
cause once logs or the crashing line are known.

**Metrics / Grafana / dashboards** (latency, 5xx counts, SLOs, "which dashboard
is provisioned", title/UID/panels, datasource health): call
`mcp__prism__metrics(query)` first (or use LIVE METRICS already injected).
Answer from series, alerts, datasource health lines, and known dashboards/panels
— for "which route" use the ranked handler/path lines. Do **not** Bash/Read
`grafana/*.json` or `.env` tokens, and do **not** `curl localhost:9090` /
`:3001` while Prism metrics are available. If LIVE METRICS shows empty/
`last=None` series, call `mcp__prism__metrics` once — never Shell-curl Grafana
or Prometheus as a substitute.

Before changing a function's behaviour or signature, get its references. Every
caller is part of the change. Trace the real flow end to end first: a small
diff in the wrong place is a second bug.

**Bug = root cause, not symptom.** The report names one path; the bug usually
lives in a shared function several paths use. Fix it there, once. One guard in
the shared function is a smaller diff than one guard per caller, and it fixes
the callers nobody reported yet.

## 3. Decide — take the first rung that holds

1. **Does this need to exist?** Speculative need → skip it and say so in one line.
2. **Already in this codebase?** A helper, type or pattern a few files over → reuse it. `mcp__prism__symbol` finds it faster than writing it.
3. **Standard library does it?** Use it.
4. **Native platform feature covers it?** `<input type="date">` over a picker library, a DB constraint over app code, CSS over JS.
5. **Already-installed dependency solves it?** Use it. Never add a dependency for what a few lines do.
6. **One line?** One line.
7. **Only then:** the minimum code that works.

If two options are the same size, take the one that is correct on edge cases.

## 4. Change — the smallest diff that is complete

- Match the surrounding code: its naming, error handling, comment density, idioms.
- Nothing unrequested: no abstraction with one implementation, no config for a value that never changes, no scaffolding "for later", no drive-by refactors or reformatting.
- Deletion over addition. Boring over clever.
- A signature change updates every caller from `references` in the same change.
- Stay inside the ticket's scope. Adjacent problems you notice go in the report, not the diff.
- A deliberate shortcut with a known ceiling (global lock, O(n²) scan, naive heuristic) gets a one-line comment naming the ceiling and the upgrade path.

**Never simplified away:** input validation at trust boundaries, error handling
that prevents data loss, authentication and authorisation checks, secrets
handling, accessibility basics, and anything the user explicitly asked to keep.

## 5. Verify — prove it before saying done

- Run the tests `references` listed for the symbols you changed. If none exist, run the nearest test file for the module.
- Non-trivial new logic (a branch, a loop, a parser, a money or security path) leaves one runnable check: one small test in the repo's existing test style, or an assert-based self-check. Trivial one-liners need none.
- Run the repo's own typecheck or lint command if it has one and it is fast.
- Walk the ticket's requirements against the diff. Each one is met, or the report says why not.
- Could not run something (no environment, needs services)? Say exactly what was not run. Never imply a check passed that did not run.

## Report

Code changes first. Then, briefly:

- what changed, as `path:line`, and which requirement each change covers
- what was verified: the command, and pass or fail
- what was skipped, and when it would be needed

A non-obvious decision that a future session would otherwise rediscover — why
an approach was rejected, a hidden coupling — gets saved in one line with
`mcp__prism__remember`.

## Boundaries

prism-build governs what you build and how you check it. prism-concise governs
how you talk; they combine. "stop prism-build" or "normal mode" turns it off
for the session.
