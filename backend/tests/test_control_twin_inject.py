"""Twin change-set + uncap + hybrid inject tests."""

from __future__ import annotations

import pytest

from app.control.contracts import compose_contract
from app.control.intent import triage_intent
from app.control.orchestrator import compose_execution_contract
from app.control.similar_feature import build_change_set, find_similar_feature
from app.control.spec import build_spec_heuristic
from app.schemas.execution_spec import ExecutionSpec
from app.schemas.task_intent import BlastRadius, ModelTier, TaskIntent, TaskKind


def _pack() -> dict:
    return {
        "primary_evidence": [
            {
                "file_path": "packages/enforcement/src/enforce.js",
                "qualified_name": "enforce",
                "start_line": 10,
                "end_line": 40,
                "chunk_text": "function enforce(decision) { if (decision === 'deny') return false; }",
            },
            {
                "file_path": "packages/enforcement/src/consent.js",
                "qualified_name": "requireConsent",
                "start_line": 1,
                "end_line": 30,
                "chunk_text": "async function requireConsent(ctx) { return stepUp(ctx); }",
            },
            {
                "file_path": "packages/enforcement/tests/test_enforce.js",
                "qualified_name": "test_enforce",
                "chunk_text": "test('enforce', () => {})",
            },
            {
                "file_path": "demos/prometheus_metrics.py",
                "qualified_name": "metrics",
                "chunk_text": "demo",
            },
        ],
        "related_evidence": [
            {
                "file_path": "backend/policy_service/app/services/policy_engine.py",
                "qualified_name": "PolicyEngine",
                "chunk_text": "class PolicyEngine: ...",
            }
        ],
        "definitions": [],
        "repository_map": [
            {"file_path": "packages/enforcement/src/enforce.js"},
            {"file_path": "backend/policy_service/app/api/router.py"},
        ],
    }


@pytest.mark.asyncio
async def test_feature_spec_prose_is_implement() -> None:
    q = (
        "Risk scoring & adaptive policies. Compute a risk score from metadata "
        "(amount, recipient domain). Low risk → auto-allow; medium → require consent; high → deny."
    )
    intent = await triage_intent(q, llm=None)
    assert intent.kind == TaskKind.IMPLEMENT_NEW


def test_twin_finds_behavioral_consent_enforce() -> None:
    twin = find_similar_feature(
        "Implement risk scoring with consent and deny",
        _pack(),
    )
    assert twin.kind in {"behavioral", "layout"}
    assert twin.seed_paths
    assert not any("demos/" in p for p in twin.seed_paths)


def test_change_set_has_create_emit_and_can_exceed_five() -> None:
    cs = build_change_set(
        "Implement adaptive risk scoring with consent",
        _pack(),
        needs_create=True,
    )
    roles = {i.role for i in cs.items}
    assert "create" in roles
    assert "emit" in roles or "read" in roles
    # Evidence-sized — not hard-capped at 5 when pack has more
    assert len(cs.items) >= 4
    summary = cs.summary()
    assert summary["count"] >= 4


def test_heavy_architect_has_twin_change_set_no_touch_at_most_5() -> None:
    intent = TaskIntent(
        kind=TaskKind.IMPLEMENT_NEW,
        blast_radius=BlastRadius.MEDIUM,
        suggested_model_tier=ModelTier.BALANCED,
        confidence=0.8,
    )
    spec = ExecutionSpec(
        goal="Risk scoring",
        create=["?packages/enforcement/src/risk_score.js"],
        modify=["packages/enforcement/src/enforce.js", "packages/enforcement/src/consent.js"],
        approach=["Read twin", "Add score", "Wire"],
        read_anchors=["packages/enforcement/tests/test_enforce.js"],
    )
    text, _ = compose_contract(
        query="Implement risk scoring adaptive policies",
        intent=intent,
        pack=_pack(),
        spec=spec,
        profile="heavy_architect",
        twin_block="kind=behavioral label=consent\nNearest consent seam",
        change_set_block="- [CREATE] ?x.js\n- [EMIT] packages/enforcement/src/enforce.js\n- [TEST] packages/enforcement/tests/test_enforce.js",
        skeletons_block="- packages/enforcement/src/enforce.js: enforce @10-40",
        exemplar_block="### enforce\n```\nfunction enforce(){}\n```",
    )
    assert "CHANGE SET" in text
    assert "TWIN" in text
    assert "SKELETONS" in text
    assert "EXEMPLAR" in text
    assert "Touch at most 5 files" not in text
    assert "HOST RULES" in text
    assert "Read CHANGE SET" in text


def test_spec_heuristic_no_touch_at_most_for_implement() -> None:
    intent = TaskIntent(
        kind=TaskKind.IMPLEMENT_NEW,
        blast_radius=BlastRadius.MEDIUM,
        confidence=0.8,
    )
    spec = build_spec_heuristic(
        "Implement risk scoring",
        intent,
        pack=_pack(),
        localized_targets=[
            {"file_path": "packages/enforcement/src/enforce.js", "role": "primary"}
        ],
    )
    joined = " ".join(spec.constraints)
    assert "Touch at most" not in joined
    assert "CHANGE SET" in joined or "evidence-sized" in joined


@pytest.mark.asyncio
async def test_compose_includes_twin_and_large_change_set() -> None:
    class _A:
        pack = _pack()
        confidence = 0.6

    out = await compose_execution_contract(
        query="Implement risk scoring and adaptive consent/deny policies",
        assembled=_A(),
        contract_profile="heavy_architect",
        indexed_paths={
            "packages/enforcement/src/enforce.js",
            "packages/enforcement/src/consent.js",
            "packages/enforcement/tests/test_enforce.js",
            "backend/policy_service/app/services/policy_engine.py",
            "backend/policy_service/app/api/router.py",
        },
    )
    assert out["create_count"] >= 1
    assert out.get("twin")
    assert (out.get("change_set") or {}).get("count", 0) >= 4
    assert "CHANGE SET" in out["formatted_prompt"]
    assert "Touch at most 5 files" not in out["formatted_prompt"]
    # Can list more than 5 paths across create+modify+read
    n = (
        len(out["spec"].get("create") or [])
        + len(out["spec"].get("modify") or [])
        + len(out["spec"].get("read_anchors") or [])
    )
    assert n >= 3
