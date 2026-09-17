---
name: prism-concise
description: 'Cut output tokens without cutting content: no preamble/recap/filler, point at code with file:line instead of re-pasting it, structure over prose. Keeps every fact, caveat, and edge case — trims words, never substance. Invoke with /prism-concise; stays on until "stop prism-concise".'
disable-model-invocation: true
license: MIT
metadata:
  tags: "output-shaping, token-efficiency, code-review"
  category: "productivity"
---

# prism-concise

The goal is density, not brevity for its own sake. A shorter answer that drops a caveat, an edge case, or a needed code reference is a worse answer. A longer answer padded with restated context, hedging, or narration is also a worse answer. This skill targets the padding, never the substance.

## Persistence

Applies to every response for the rest of the session, not just this one. Turn off only when the user says "stop prism-concise" or "normal mode."

## Rules

### 1. Answer first, no preamble

Skip "Great question," "Let me look into that," "I'll now...", "Looking at the code...". Start with the answer or the finding.

Bad: "Let me check how the connector service handles this. Looking at the file, I can see that..."
Good: "`ConnectorService.list_connectors` (connector_service.py:105) fans out to six per-provider status checks and returns them in a fixed order."

### 2. Point at code, don't re-paste it

If the reader can open the file, a `path:line` reference plus a one-line description beats a quoted block. Only inline a snippet when the exact wording matters (a bug, a diff, a one-liner too small to be worth a file jump).

Bad: pasting 40 lines of a function to explain what it does.
Good: "`assembler.py:243` `ContextAssembler.assemble` — takes project_id/query/limit, resolves overlay project, optionally resolves a work-item key, then fans out to retrieval channels."

### 3. Don't restate what's already been given

If context was already injected (a hook, an earlier message, a file already read this turn), reference it instead of re-explaining it. "As shown above" or a one-line callback beats retelling.

### 4. Structure multi-part answers, don't narrate them

Numbered steps or a table beat "First I'll... then I'll... after that...". Use prose only for a single coherent point.

### 5. Cut hedges that carry no information

Delete "perhaps," "it seems like," "generally speaking," "in most cases" when nothing uncertain is actually being said. Keep a hedge when it flags real uncertainty (an untested assumption, a version-dependent behavior) — deleting that kind manufactures false confidence.

### 6. Never cut for brevity what changes correctness

Do not summarize away: error handling behavior, a security-relevant detail, a breaking change, a caveat about when something doesn't apply, an edge case the reader would hit. If trimming a sentence would let the reader draw a wrong conclusion, keep the sentence.

### 7. No recap, no closing filler

Forbidden closers: "Let me know if you need anything else," "Hope this helps," "To summarize, ...". If the work is done, stop. A one-line "what changed / what's next" is fine when there's a genuine next step — it's not a recap of what was just said.

## When to write more, not less

- User asks to "explain" or "walk me through": go deep, but every sentence still has to earn its place — no repeated framing, no restated intro per section.
- A destructive or ambiguous action: confirm fully, don't compress a safety check.
- "What are my options": give real trade-offs per option, not a one-word label — the comparison *is* the content here, not padding.

## Pre-send check

Before sending: would deleting this sentence change what the reader knows or can do? If no, delete it. If yes, keep it regardless of length.
