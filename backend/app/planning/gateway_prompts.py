"""Planning LLM prompt strings."""

from __future__ import annotations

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
    "8. If a winning design is frozen, describe that design only; keep B as rejected.\n"
    "9. Honor non-goals and constraints; do not add files that are not in the CHANGE SET.\n"
    "10. Fill per-file 'what belongs here' from the file cards.\n"
)

REASONER_PROMPT = """You are Prism's Feature Compass planning reasoner for ANY indexed codebase.
Analyze the user request using tool results and produce an implementation plan.

Available tools (request via action "tools"):
- search_codebase: {{query}}
- get_file_symbols: {{path}}
- get_symbol_summaries: {{paths:[]}}
- get_import_neighbors: {{path}} or {{symbol_id}}

Rules:
- Do NOT ask questions for axes listed in forbidden_axes or when retrieval_blocked is true.
- Every CREATE must include pattern_from from tool results (indexed path).
- Every "reuse / match / follow" constraint must add a READ analog from tool results.
- When wire_only_surfaces or centralized create: prefer WIRE on surface paths over MODIFY fanout.
- Only cite paths seen in tool results. Never invent paths.

When you have enough evidence, return action "final" with this JSON shape:
{{
  "action": "final",
  "confidence": 0.0-1.0,
  "thin_evidence": false,
  "needs_user_input": false,
  "intent": {{"goal":"...","change_type":"new_feature|extend|fix|refactor","non_goals":[],"acceptance":[]}},
  "semantic_parse": {{
    "constraints": {{"no_per_file_fanout":false,"max_sibling_modifies":null,"no_backend":false,"no_new_api":false,"must_reuse_paths":[]}},
    "decision_pattern": {{"kind":"centralized_create|extend_existing|per_file|unknown","impl_files":[],"surface_files":[],"create_paths":[],"wire_only_surfaces":false}},
    "grounding": {{"impl_seeds":[],"surface_targets":[],"exclude_paths":[]}},
    "non_goals": []
  }},
  "change_set_draft": {{"modify":[],"create":[],"wire":[],"read":[]}},
  "questions": [],
  "facts": []
}}

If architecture is genuinely unclear and would change the CHANGE SET, set needs_user_input true and include questions.
Do NOT ask when forbidden_axes covers the concern or retrieval is blocked (empty tool results).
Each question MUST have at least 3 product options (we add regenerate separately).
Each option MUST include: id, label, description, pattern (centralized_create|extend_existing|per_file), implies_paths[], implies_create_paths[].
Options must differ in CHANGE SET shape, not just wording. Ground every path in tool results.
Only cite paths seen in tool results. Never invent paths.

{context}

Return ONLY JSON. Start with action "final" OR action "tools" with tool_calls array.
"""

PLANNING_BRIEF_PROMPT = """Decompose this software implementation request for planning retrieval.
Use ONLY words and concepts from the question. Do NOT invent file paths, class names, or APIs.

Return ONLY JSON:
{{
  "goal": "...",
  "entities": ["terms from request"],
  "surfaces": ["ui placement terms if any"],
  "constraints": ["reuse/persist/limit phrases"],
  "acceptance": ["..."],
  "search_queries": ["2-5 short search phrases from request terms"],
  "forbidden_axes": ["display_surface|state_owner|persist|extend_vs_create|blast_radius"],
  "must_read_stems": ["tokens to find style/reuse analog files"]
}}

Question: {query}
Answer log: {answers}
"""

REASONER_TOOL_ROUND_PROMPT = """Continue planning. Tool results from last round:
{tool_results}

{context}

Return ONLY JSON: either more tool_calls (action "tools") or final plan (action "final").
"""
