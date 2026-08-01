"""Heavy-inject SLOs — greenfield CREATE, phrasing stability, demote demos."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.control.contracts import compose_contract, contract_profile_for_provider
from app.control.create_plan import (
    detect_needs_create,
    is_demoted_emit_path,
    partition_edit_targets,
    propose_create_paths,
)
from app.control.intent import normalize_phrasing, triage_intent
from app.control.localize import localize_targets
from app.control.orchestrator import compose_execution_contract
from app.control.spec import build_spec_heuristic
from app.control.contract_validate import validate_and_repair_spec
from app.schemas.task_intent import BlastRadius, TaskIntent, TaskKind

_ROOT = Path(__file__).parent / "fixtures" / "control_goldens"
_GREEN = _ROOT / "greenfield.json"


@pytest.fixture(scope="module")
def greenfield() -> list[dict]:
    return json.loads(_GREEN.read_text(encoding="utf-8"))


@pytest.mark.asyncio
async def test_slo_empty_create_on_greenfield_is_zero(greenfield: list[dict]) -> None:
    """CI SLO: empty_create_on_greenfield == 0."""
    cases = [c for c in greenfield if c.get("expect_create_nonempty")]
    assert cases
    empty = 0
    for c in cases:
        intent = await triage_intent(c["query"], llm=None)
        pack = c.get("pack") or {
            "primary_evidence": [
                {
                    "file_path": "backend/token_service/app/services/x.py",
                    "chunk_text": "x",
                }
            ],
            "definitions": [],
        }
        targets = localize_targets(pack)
        spec = build_spec_heuristic(
            c["query"],
            intent,
            pack=pack,
            localized_targets=targets,
        )
        repaired, _, _ = validate_and_repair_spec(
            spec,
            intent=intent,
            query=c["query"],
            pack=pack,
            seed_paths=[t["file_path"] for t in targets if t.get("file_path")],
        )
        if not repaired.create:
            empty += 1
    assert empty == 0, f"empty_create_on_greenfield={empty} (SLO=0)"


@pytest.mark.asyncio
async def test_greenfield_compose_nonempty_create(greenfield: list[dict]) -> None:
    row = next(c for c in greenfield if c["id"] == "greenfield_slack_alerts")

    class _A:
        pack = row["pack"]
        confidence = 0.55

    intent = await triage_intent(row["query"], llm=None)
    contract = await compose_execution_contract(
        query=row["query"],
        assembled=_A(),
        intent=intent,
        contract_profile="heavy_architect",
        indexed_paths={
            "backend/token_service/app/services/billing_service.py",
            "backend/token_service/app/api/router.py",
            "demos/prometheus_metrics.py",
        },
    )
    assert contract["create_count"] >= 1
    assert contract["spec"]["create"]
    assert "APPROACH" in contract["formatted_prompt"]
    assert "CREATE" in contract["formatted_prompt"]
    # Demos should not be sole MODIFY emit preferred over services
    modify = contract["spec"]["modify"]
    assert not any("demos/" in m for m in modify) or len(modify) == 0


@pytest.mark.asyncio
async def test_phrasing_stability_kind(greenfield: list[dict]) -> None:
    a = next(c for c in greenfield if c["id"] == "greenfield_phrasing_a")
    b = next(c for c in greenfield if c["id"] == "greenfield_phrasing_b")
    ia = await triage_intent(a["query"], llm=None)
    ib = await triage_intent(b["query"], llm=None)
    assert ia.kind == ib.kind == TaskKind.IMPLEMENT_NEW
    # Normalized queries share capability tokens
    na = normalize_phrasing(a["query"]).lower()
    nb = normalize_phrasing(b["query"]).lower()
    assert "slack" in na and "slack" in nb


def test_profile_matrix_from_goldens(greenfield: list[dict]) -> None:
    for c in greenfield:
        if not c.get("expect_profile_cursor"):
            continue
        # Build intent heuristically
        if c["expected_kind"] == "locate":
            intent = TaskIntent(kind=TaskKind.LOCATE, confidence=0.9)
        else:
            intent = TaskIntent(
                kind=TaskKind.IMPLEMENT_NEW,
                blast_radius=BlastRadius.MEDIUM,
                confidence=0.8,
            )
        assert (
            contract_profile_for_provider("cursor", intent=intent)
            == c["expect_profile_cursor"]
        )


def test_demote_demos_not_emit() -> None:
    assert is_demoted_emit_path("demos/prometheus_metrics.py")
    assert is_demoted_emit_path("apps/admin/components/x.tsx")
    targets = [
        {"file_path": "demos/prometheus_metrics.py", "role": "primary"},
        {"file_path": "backend/token_service/app/services/billing_service.py", "role": "primary"},
        {"file_path": "backend/token_service/app/api/router.py", "role": "primary"},
    ]
    emit, read, _ = partition_edit_targets(
        targets, query="add slack alerts", intent_kind="implement_new"
    )
    assert "demos/prometheus_metrics.py" not in emit
    assert "demos/prometheus_metrics.py" in read or "demos/prometheus_metrics.py" not in emit
    assert any("router" in e or "billing" in e for e in emit)


def test_propose_create_always_for_seeds() -> None:
    paths = propose_create_paths(
        "Add Slack webhook alerts",
        ["backend/token_service/app/services/billing_service.py"],
        max_new=2,
    )
    assert paths
    assert all(p.startswith("?") for p in paths)


def test_needs_create_greenfield() -> None:
    thin = {
        "primary_evidence": [
            {"file_path": "backend/token_service/app/services/billing_service.py"}
        ]
    }
    assert detect_needs_create(
        "Implement Slack PagerDuty webhook alerts",
        pack=thin,
        intent_kind="implement_new",
    )


def test_invented_modify_rate_slo() -> None:
    """CI SLO: invented_modify_rate < 0.05 on fixture after ground+partition."""
    from app.control.change_plan import ground_change_plan
    from app.schemas.execution_spec import ExecutionSpec

    indexed = {
        "backend/token_service/app/services/billing_service.py",
        "backend/token_service/app/api/router.py",
    }
    pack = {
        "primary_evidence": [
            {"file_path": "backend/token_service/app/services/billing_service.py"}
        ]
    }
    # 20 real + 1 invented
    modify = [
        "backend/token_service/app/services/billing_service.py",
        "backend/token_service/app/api/router.py",
    ] + [f"invented/path_{i}.py" for i in range(1)]
    spec = ExecutionSpec(modify=modify, create=["?backend/alerts.py"], max_files=5)
    grounded, warnings = ground_change_plan(spec, pack=pack, indexed_paths=indexed)
    invented_kept = [m for m in grounded.modify if m.startswith("invented/")]
    rate = len(invented_kept) / max(1, len(modify))
    assert rate < 0.05
    assert any("Rejected invented" in w for w in warnings)


def test_host_tool_token_target_documented() -> None:
    """Document −50% host tool-call target vs skinny-digest baseline (trajectory note)."""
    note = (_ROOT / "slo_notes.md")
    assert note.exists()
    text = note.read_text(encoding="utf-8")
    assert "50%" in text or "−50%" in text or "-50%" in text
