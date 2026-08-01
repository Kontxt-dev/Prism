"""Control-plane eval fixtures — intent, contracts, localize, tokens, grounding."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.control.change_plan import ground_change_plan
from app.control.contracts import compose_contract, contract_profile_for_provider
from app.control.intent import triage_intent
from app.control.localize import localize_targets
from app.control.llm_policy import should_call_intent_llm, should_call_spec_llm
from app.schemas.execution_spec import ExecutionSpec
from app.schemas.task_intent import BlastRadius, TaskIntent, TaskKind

_ROOT = Path(__file__).parent / "fixtures" / "control_goldens"
_CASES = _ROOT / "cases.json"
_LOCATE = _ROOT / "locate.json"
_WRONG = _ROOT / "wrong_path.json"
_IMPL = _ROOT / "implement.json"


@pytest.fixture(scope="module")
def cases() -> list[dict]:
    if not _CASES.exists():
        pytest.skip("control goldens missing")
    return json.loads(_CASES.read_text(encoding="utf-8"))


@pytest.mark.asyncio
async def test_intent_golden_accuracy(cases: list[dict]) -> None:
    labeled = [c for c in cases if c.get("expected_kind")]
    assert labeled, "need labeled intent cases"
    ok = 0
    for c in labeled:
        intent = await triage_intent(c["query"], llm=None)
        if intent.kind.value == c["expected_kind"]:
            ok += 1
    accuracy = ok / len(labeled)
    assert accuracy >= 0.9, f"intent accuracy {accuracy:.2%} < 90% ({ok}/{len(labeled)})"


@pytest.mark.asyncio
async def test_contract_kind_matches_intent(cases: list[dict]) -> None:
    for c in cases:
        intent = await triage_intent(c["query"], llm=None)
        spec = ExecutionSpec(goal=c["query"][:120], modify=["a.py"])
        _, kind = compose_contract(
            query=c["query"],
            intent=intent,
            pack={"primary_evidence": [{"file_path": "a.py", "chunk_text": "x"}]},
            spec=spec,
        )
        if c.get("expected_contract"):
            assert kind == c["expected_contract"] or intent.contract_kind == c["expected_contract"]


def test_locate_gold_in_localized_top5() -> None:
    rows = json.loads(_LOCATE.read_text(encoding="utf-8"))
    hits = 0
    for row in rows:
        gold = set(row["gold_paths"])
        pack = {
            "primary_evidence": [
                {"file_path": p, "start_line": 1, "end_line": 10} for p in row["gold_paths"]
            ]
            + [{"file_path": "noise/other.py", "start_line": 1, "end_line": 2}],
            "definitions": [],
            "related_evidence": [],
        }
        paths = {t["file_path"] for t in localize_targets(pack, max_files=5)}
        if gold & paths:
            hits += 1
    assert hits / len(rows) >= 0.8


def test_wrong_path_not_preferred_in_localize() -> None:
    rows = json.loads(_WRONG.read_text(encoding="utf-8"))
    false_in_primary = 0
    total = 0
    for row in rows:
        false_paths = row["false_paths"]
        pack = {
            "primary_evidence": [
                {"file_path": "backend/app/control/intent.py", "start_line": 1, "end_line": 5}
            ],
            "related_evidence": [{"file_path": p} for p in false_paths],
            "definitions": [],
        }
        tops = [t["file_path"] for t in localize_targets(pack, max_files=3)]
        total += 1
        if tops and tops[0] in false_paths:
            false_in_primary += 1
    rate = false_in_primary / max(1, total)
    assert rate < 0.05


def test_grounding_invented_modify_rate() -> None:
    spec = ExecutionSpec(
        modify=[
            "backend/app/control/intent.py",
            "backend/app/does_not_exist_zz.py",
            "backend/app/also_fake_yy.py",
        ],
        create=[],
        max_files=4,
    )
    pack = {"primary_evidence": [{"file_path": "backend/app/control/intent.py"}]}
    indexed = {"backend/app/control/intent.py", "backend/app/control/contracts.py"}
    grounded, warnings = ground_change_plan(spec, pack=pack, indexed_paths=indexed)
    rejected = sum(1 for w in warnings if "Rejected invented" in w)
    assert rejected >= 2
    assert "backend/app/does_not_exist_zz.py" not in grounded.modify
    invented_rate = rejected / 3
    assert invented_rate >= 0.5  # majority invented rejected


def test_slim_smaller_than_heavy_architect() -> None:
    intent = TaskIntent(kind=TaskKind.IMPLEMENT_NEW, confidence=0.8)
    pack = {
        "primary_evidence": [
            {
                "file_path": "a.py",
                "chunk_text": "x" * 800,
                "qualified_name": "foo",
                "start_line": 1,
                "end_line": 40,
            }
        ]
        * 3,
        "definitions": [],
        "repository_map": [{"file_path": "a.py"}],
    }
    spec = ExecutionSpec(
        goal="Add feature",
        create=["b.py"],
        modify=["a.py"],
        approach=["step1"],
        done_when=["works"],
    )
    slim, _ = compose_contract(
        query="Add feature X",
        intent=intent,
        pack=pack,
        spec=spec,
        profile="slim",
    )
    heavy, _ = compose_contract(
        query="Add feature X",
        intent=intent,
        pack=pack,
        spec=spec,
        profile="heavy_architect",
    )
    assert len(slim) < len(heavy)
    assert "HEAVY ARCHITECT" in heavy
    assert "APPROACH" in heavy
    assert "CREATE" in heavy


def test_llm_policy_skips_high_conf() -> None:
    high = TaskIntent(kind=TaskKind.LOCATE, confidence=0.9)
    assert not should_call_intent_llm(high)
    assert not should_call_spec_llm(high)
    medium_impl = TaskIntent(
        kind=TaskKind.IMPLEMENT_NEW,
        blast_radius=BlastRadius.MEDIUM,
        confidence=0.8,
    )
    assert should_call_spec_llm(medium_impl)
    big = TaskIntent(
        kind=TaskKind.IMPLEMENT_NEW,
        blast_radius=BlastRadius.BIG,
        confidence=0.5,
    )
    assert should_call_spec_llm(big)


def test_cursor_profile_matrix() -> None:
    locate = TaskIntent(kind=TaskKind.LOCATE, confidence=0.9)
    assert contract_profile_for_provider("cursor", intent=locate) == "slim"
    impl = TaskIntent(
        kind=TaskKind.IMPLEMENT_NEW,
        blast_radius=BlastRadius.MEDIUM,
        confidence=0.8,
    )
    assert contract_profile_for_provider("cursor", intent=impl) == "heavy_architect"
    fix_med = TaskIntent(
        kind=TaskKind.FIX,
        blast_radius=BlastRadius.MEDIUM,
        confidence=0.8,
    )
    assert contract_profile_for_provider("cursor", intent=fix_med) == "heavy_fix"
    grill = TaskIntent(
        kind=TaskKind.IMPLEMENT_NEW,
        confidence=0.4,
        needs_grill=True,
        blast_radius=BlastRadius.BIG,
    )
    assert contract_profile_for_provider("cursor", intent=grill) == "full"


def test_implement_goldens_have_ponytail() -> None:
    rows = json.loads(_IMPL.read_text(encoding="utf-8"))
    intent = TaskIntent(kind=TaskKind.IMPLEMENT_NEW, confidence=0.8)
    spec = ExecutionSpec(goal="g", modify=["a.py"], create=["b.py"])
    for row in rows:
        text, _ = compose_contract(
            query=row["query"],
            intent=intent,
            pack={"primary_evidence": [{"file_path": "a.py", "chunk_text": "x"}]},
            spec=spec,
            profile="full",
        )
        if row.get("expect_ponytail"):
            assert "Ponytail" in text or "PONYTAIL" in text
