"""Planning LLM prompt strings."""

from __future__ import annotations

INTENT_PROMPT = """You are Prism's architecture intent parser.
Given a vague feature request and retrieved seed files from THIS repo, produce TWO competing designs a senior engineer would debate.
Rules:
- Cite only file paths that appear in the seeds JSON. Never invent paths.
- Designs must disagree on at least one ownership/placement decision.
- Do not write implementation code.
Return ONLY JSON:
{{
  "intent": {{"goal":"...","change_type":"new_feature|extend|fix|refactor","non_goals":[],"acceptance":[]}},
  "competing_designs": {{
    "A": {{"name":"...","summary":"...","files":["path"]}},
    "B": {{"name":"...","summary":"...","files":["path"]}}
  }}
}}

Request: {request}
Seeds: {seeds}
"""

QUESTION_PROMPT = """You compile select-only questions for a developer.
The user NEVER types. Each question has 2-4 product options plus we will add regenerate.
Rules:
- 1 to {batch} questions.
- header max 12 characters.
- recommended option matches existing architecture.
- Every product option MUST imply a different CHANGE SET (different files). Merge if same files.
- Ground descriptions in analog paths from the repo.
- Do not ask anything in rejected_concerns.
Return ONLY JSON:
{{"questions":[{{"id":"D1","header":"...","question":"...?","multi_select":false,"recommended":"opt_id","options":[{{"id":"...","label":"...","description":"...","implies":"..."}}]}}]}}

Open decisions: {decisions}
Design A: {design_a}
Design B: {design_b}
Rejected: {rejected}
Rejected option labels (do not repeat): {rejected_labels}
"""

CRITIC_PROMPT = """You are Prism's Ask-or-Assume critic. You MUST NOT search the codebase.
Decide which open concerns are blocking product/architecture questions vs already decided.
Return ONLY JSON:
{{"promote_facts":[{{"claim":"...","evidence_paths":[]}}],"drop_concerns":["..."],"open_decisions":[{{"id":"...","concern":"...","splits_designs":true,"why_blocking":"..."}}],"thin_evidence":false}}

Rules:
- Drop framework/tests questions the repo already answered.
- Unanswerable internal symbol names → thin_evidence true, do not ask.
- Only keep concerns that would change the CHANGE SET.

Task ledger excerpt: {ledger}
"""

PROMPT_CRITIC_PROMPT = """Validate this implementation contract. Return JSON only:
{{"ok":true|false,"errors":["..."]}}
Fail if any required section is empty, any MODIFY path is invented, CREATE lacks pattern_from,
implementation function bodies appear in fences, or ABSTAIN is non-empty (unless allow_abstain={allow_abstain}).

Contract:
{contract}
"""

COMPOSER_SYSTEM = (
    "You are Prism's prompt composer. Emit a complete implementation contract for a coding agent.\n"
    "OUTPUT CONTRACT (strict):\n"
    "1. Output ONLY the final composed prompt — no preamble.\n"
    "2. Include ALL nine sections in order: Intent, Decisions, Architecture, Complete CHANGE SET, "
    "Per-file contract, Task ladder, Invariants / constraints, Definition of done, ABSTAIN.\n"
    "3. If any required section would be empty, you have failed — do not omit the heading.\n"
    "4. Cite files as path:start-end when evidence supports them; do not invent paths.\n"
    "5. Do NOT write implementation function bodies. Signatures and 'what belongs in this file' only.\n"
    "6. List EVERY path in the CHANGE SET. Token limits apply to excerpts, not the file list.\n"
    "7. ABSTAIN must be empty unless the ledger says unresolved stall decisions remain.\n"
)
