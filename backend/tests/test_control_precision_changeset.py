"""Precision CHANGE SET / twin behavior / no README-emit regressions."""

from __future__ import annotations

import pytest

from app.control.create_plan import is_emit_path, is_never_emit_path, propose_create_paths
from app.control.orchestrator import compose_execution_contract
from app.control.similar_feature import (
    build_change_set,
    exemplar_snippets_from_pack,
    find_similar_feature,
    query_wants_behavior,
)


def _baseline_pack() -> dict:
    return {
        "primary_evidence": [
            {
                "file_path": "backend/policy_service/app/api/routes/consent.py",
                "qualified_name": "action_dict",
                "start_line": 146,
                "end_line": 146,
                "chunk_text": 'action_dict = {"service": act.service, "name": act.name, "metadata": act.metadata}',
            },
            {
                "file_path": "backend/token_service/app/services/token_service.py",
                "qualified_name": "mint_token",
                "start_line": 18,
                "end_line": 63,
                "chunk_text": "def mint_token(...): ...",
            },
            {
                "file_path": "backend/token_service/app/services/token_service.py",
                "qualified_name": "revoke_token",
                "start_line": 66,
                "end_line": 74,
                "chunk_text": "def revoke_token(db, token_id): ...",
            },
            {
                "file_path": "PHASE2_README.md",
                "qualified_name": "readme",
                "chunk_text": "## Behavior docs",
            },
            {
                "file_path": "packages/enforcement/README.md",
                "chunk_text": "## Behavior\n1. Local validation",
            },
            {
                "file_path": "packages/enforcement/src/policy.js",
                "qualified_name": "ACTION_SCOPE_MAP",
                "start_line": 4,
                "end_line": 8,
                "chunk_text": "ACTION_SCOPE_MAP = { send_email: 'email:send' }",
            },
            {
                "file_path": "backend/policy_service/app/services/evaluator.py",
                "qualified_name": "evaluate",
                "start_line": 100,
                "end_line": 140,
                "chunk_text": "def evaluate(context, policy): ...",
            },
            {
                "file_path": "backend/policy_service/app/api/routes/enforce.py",
                "qualified_name": "_parse_action",
                "start_line": 40,
                "end_line": 45,
                "chunk_text": "def _parse_action(body): ...",
            },
            {
                "file_path": "packages/enforcement_py/alloist_enforce/enforcement.py",
                "qualified_name": "high_risk_actions",
                "chunk_text": "high_risk_actions = []",
            },
            {
                "file_path": "packages/backend_metrics/alloist_metrics/middleware.py",
                "qualified_name": "_normalize_path",
                "chunk_text": "def _normalize_path(p): ...",
            },
            {
                "file_path": "demos/revoke_demo.py",
                "qualified_name": "revoke_token",
                "chunk_text": "demo",
            },
            {
                "file_path": "apps/admin/lib/api.ts",
                "qualified_name": "revokeToken",
                "chunk_text": "export async function revokeToken()",
            },
        ],
        "related_evidence": [
            {
                "file_path": "backend/policy_service/tests/test_evaluator.py",
                "qualified_name": "test_eval",
                "chunk_text": "def test_eval(): ...",
            }
        ],
        "definitions": [],
        "repository_map": [
            {"file_path": "backend/policy_service/app/api/router.py"},
        ],
    }


BASELINE_Q = (
    "implement Baseline normal agent behavior (actions/min, new action types, "
    "unusual metadata). Spike or novel patterns trigger alerts, temporary scope "
    "shrink, or automatic token revocation."
)


def test_never_emit_markdown_and_readme() -> None:
    assert is_never_emit_path("packages/enforcement/README.md")
    assert is_never_emit_path("PHASE2_README.md")
    assert not is_emit_path("packages/enforcement/README.md")
    assert is_emit_path("backend/policy_service/app/services/evaluator.py")


def test_query_wants_behavior() -> None:
    assert query_wants_behavior(BASELINE_Q)


def test_twin_prefers_behavior_over_generic_auth() -> None:
    twin = find_similar_feature(BASELINE_Q, _baseline_pack())
    assert twin.kind == "behavioral"
    assert twin.label in {"behavior", "enforce", "policy", "revoke", "metrics"}
    seeds = " ".join(twin.seed_paths)
    assert "evaluator" in seeds or "enforc" in seeds or "policy" in seeds
    assert not any(p.endswith(".md") for p in twin.seed_paths)


def test_change_set_no_readme_emit_role_budgets() -> None:
    cs = build_change_set(BASELINE_Q, _baseline_pack(), needs_create=True)
    emit = [i.path for i in cs.items if i.role == "emit"]
    assert not any(p.endswith(".md") or "README" in p for p in emit)
    assert not any("demos/" in p for p in emit)
    assert not any("apps/admin" in p for p in emit)
    assert any("evaluator" in p or "enforce" in p for p in emit)
    assert sum(1 for i in cs.items if i.role == "emit") <= 8
    assert sum(1 for i in cs.items if i.role == "create") >= 1
    creates = [i.path for i in cs.items if i.role == "create"]
    assert all("alembic" not in c for c in creates)
    # Sibling of highest-ranked seed (evaluator under …/services) — not a hardcoded package
    assert any("/services/" in c for c in creates)


def test_propose_create_is_seed_sibling_any_repo() -> None:
    """CREATE parent must come from seeds — never a fixed foreign package path."""
    go_paths = propose_create_paths(
        "implement rate limit middleware for spikes",
        ["cmd/api/main.go", "internal/middleware/auth.go", "internal/handlers/users.go"],
        max_new=2,
        prefer_behavior_layout=True,
    )
    assert go_paths
    assert all(p.startswith("?internal/") for p in go_paths)
    assert not any("policy_service" in p for p in go_paths)

    ts_paths = propose_create_paths(
        "add anomaly scoring",
        ["apps/web/src/handlers/checkout.ts", "apps/web/src/lib/api.ts"],
        max_new=1,
        prefer_behavior_layout=True,
    )
    assert ts_paths
    assert "handlers" in ts_paths[0] or "src" in ts_paths[0]
    assert "policy_service" not in ts_paths[0]

    empty = propose_create_paths("implement baseline behavior", [], max_new=1)
    assert empty
    assert empty[0].startswith("?src/")
    assert "policy_service" not in empty[0]


def test_universal_pack_change_set() -> None:
    pack = {
        "primary_evidence": [
            {
                "file_path": "services/risk/anomaly_detector.py",
                "qualified_name": "detect",
                "chunk_text": "def detect(events): ...",
            },
            {
                "file_path": "services/risk/handlers/enforce.py",
                "qualified_name": "enforce_scope",
                "chunk_text": "def enforce_scope(): ...",
            },
            {
                "file_path": "services/auth/jwt.py",
                "qualified_name": "mint_token",
                "chunk_text": "def mint_token(): ...",
            },
            {
                "file_path": "docs/BEHAVIOR.md",
                "chunk_text": "## Behavior",
            },
        ],
        "related_evidence": [],
        "definitions": [],
        "repository_map": [{"file_path": "services/risk/__init__.py"}],
    }
    cs = build_change_set(BASELINE_Q, pack, needs_create=True)
    emit = [i.path for i in cs.items if i.role == "emit"]
    assert not any(p.endswith(".md") for p in emit)
    assert any("risk" in p or "anomaly" in p or "enforce" in p for p in emit)
    creates = [i.path for i in cs.items if i.role == "create"]
    assert creates
    assert all("policy_service" not in c for c in creates)
    assert any("services/risk" in c or "/handlers" in c for c in creates)


def test_exemplars_skip_readme() -> None:
    text = exemplar_snippets_from_pack(
        _baseline_pack(),
        [
            "packages/enforcement/README.md",
            "backend/policy_service/app/services/evaluator.py",
            "backend/policy_service/app/api/routes/enforce.py",
        ],
    )
    assert "README.md" not in text
    assert "evaluator" in text or "enforce" in text


def test_propose_create_behavior_layout() -> None:
    paths = propose_create_paths(
        BASELINE_Q,
        ["backend/policy_service/app/services/evaluator.py"],
        max_new=2,
        prefer_behavior_layout=True,
    )
    assert paths
    assert all("alembic" not in p for p in paths)
    # Seed sibling under services/ — Alloist fixture happens to use policy_service
    assert any("/services/" in p for p in paths)
    assert all(p.startswith("?backend/policy_service/app/services/") for p in paths)


@pytest.mark.asyncio
async def test_compose_baseline_precision() -> None:
    class _A:
        pack = _baseline_pack()
        confidence = 0.4  # thin retrieval answerability

    out = await compose_execution_contract(
        query=BASELINE_Q,
        assembled=_A(),
        contract_profile="heavy_architect",
        indexed_paths={
            "backend/policy_service/app/services/evaluator.py",
            "backend/policy_service/app/api/routes/enforce.py",
            "backend/token_service/app/services/token_service.py",
            "packages/enforcement/src/policy.js",
        },
    )
    text = out["formatted_prompt"]
    assert "CHANGE SET" in text
    assert "packages/enforcement/README.md" not in text.split("## EXEMPLAR")[0] or (
        "[EMIT] packages/enforcement/README.md" not in text
    )
    assert "[EMIT] packages/enforcement/README.md" not in text
    assert "[EMIT] PHASE2_README.md" not in text
    assert out["create_count"] >= 1
    create_joined = " ".join(out["spec"]["create"])
    assert "alembic" not in create_joined
    # Placement should lift confidence above pure 0.40 retrieval crush
    assert out["confidence"] >= 0.5 or out.get("placement_confidence", 0) >= 0.5
    assert (out.get("twin") or {}).get("label") != "auth" or "evaluator" in str(
        out.get("twin")
    )
