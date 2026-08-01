# Control-plane heavy-inject + twin change-set SLOs

## CI (fail build)

| Metric | Target |
|--------|--------|
| `empty_create_on_greenfield` | **0** on `greenfield.json` labeled set |
| `invented_modify_rate` | **< 0.05** after index grounding |
| Heavy implement contract | Contains **APPROACH** + **CREATE** + **CHANGE SET** (no “Touch at most 5 files”) |
| Twin / change-set | Implement compose exposes `twin` + `change_set.count` ≥ pack evidence |

## Precision (repo-agnostic)

| Metric | Target |
|--------|--------|
| README / PHASE_*.md as EMIT | **0** |
| demos/admin as EMIT | **0** unless queried |
| CREATE under alembic | **0** |
| CREATE parent | Sibling of ranked pack seed only — **never** a hardcoded package path |
| Behavior twin | Prefer evaluator/enforce/policy/handlers over mint_token-only auth |
| Role budgets | emit≤8 test≤4 read≤6 create≤2 |
| Host double-fetch | After heavy implement: no locate rewrite of same task |

See `test_control_precision_changeset.py` (Alloist fixture + universal pack).

On 10 implement fixtures, host **Grep+Glob+Explore** tool-call tokens should be **≤ −50%** vs skinny-digest / empty-CREATE thrash baseline.

Accept **higher inject size** (CHANGE SET + skeletons + exemplars) in exchange for fewer blind exploration tools. KPI is host exploration tokens, not fewer files edited.

## Observability

- Sessions UI → **Injected prompt** tab shows exact `formatted_prompt`
- Session `retrieved_context` stores `formatted_prompt`, `twin`, `change_set`

## Telemetry fields

- `contract_profile`, `create_count`, `architect_llm_ms`, `architect_source`
- `cache_hit`, `validation_repairs`, `needs_create`, `pack_hash`
- `twin.kind`, `change_set.count`
