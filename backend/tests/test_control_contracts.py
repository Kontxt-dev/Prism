"""Contract composer tests — dual fix vs implement + policies."""

from __future__ import annotations

from app.control.contracts import compose_contract
from app.control.review import review_diff
from app.schemas.execution_spec import ExecutionSpec
from app.schemas.task_intent import BlastRadius, ModelTier, TaskIntent, TaskKind


def _pack() -> dict:
    return {
        "repository_map": [{"file_path": "backend/app/control/intent.py"}],
        "primary_evidence": [
            {
                "file_path": "backend/app/control/intent.py",
                "qualified_name": "triage_intent",
                "start_line": 1,
                "end_line": 20,
                "chunk_text": "async def triage_intent(...): ...",
            }
        ],
        "definitions": [],
        "warnings": [],
    }


def test_locate_contract_evidence_first() -> None:
    intent = TaskIntent(kind=TaskKind.LOCATE, confidence=0.9)
    spec = ExecutionSpec(goal="Find triage", modify=["backend/app/control/intent.py"])
    text, kind = compose_contract(
        query="Where is triage_intent?",
        intent=intent,
        pack=_pack(),
        spec=spec,
    )
    assert kind == "locate"
    assert "HEAVY FIX" in text or "LOCATE" in text or "slim" in text.lower()
    assert "MAP" in text or "REPOSITORY MAP" in text
    assert "LOCALIZE" in text
    assert "PONYTAIL" not in text


def test_digest_contract_profile() -> None:
    intent = TaskIntent(kind=TaskKind.IMPLEMENT_NEW, confidence=0.85)
    spec = ExecutionSpec(goal="Add API", create=["x.py"], modify=["y.py"])
    text, kind = compose_contract(
        query="Add API",
        intent=intent,
        pack=_pack(),
        spec=spec,
        profile="digest",
    )
    assert kind == "implement_new"
    assert "slim" in text.lower() or "PRISM CONTRACT (slim)" in text or "digest" in text.lower()
    assert len(text) < 3500


def test_heavy_architect_has_approach_and_create() -> None:
    intent = TaskIntent(
        kind=TaskKind.IMPLEMENT_NEW,
        blast_radius=BlastRadius.MEDIUM,
        suggested_model_tier=ModelTier.BALANCED,
        confidence=0.8,
    )
    spec = ExecutionSpec(
        goal="Add alerts",
        create=["?backend/alerts_service.py"],
        modify=["backend/token_service/app/api/router.py"],
        approach=["Read anchors", "Create module", "Wire router"],
        read_anchors=["backend/token_service/app/services/billing_service.py"],
    )
    text, kind = compose_contract(
        query="Add Slack/PagerDuty webhook alerts",
        intent=intent,
        pack=_pack(),
        spec=spec,
        profile="heavy_architect",
    )
    assert kind == "implement_new"
    assert "HEAVY ARCHITECT" in text
    assert "APPROACH" in text
    assert "CREATE" in text
    assert "?backend/alerts_service.py" in text
    assert "POLICY" in text


def test_digest_with_dict_repository_map() -> None:
    """Packer stores repository_map as {files,symbols}; must not KeyError on slice."""
    intent = TaskIntent(kind=TaskKind.IMPLEMENT_NEW, confidence=0.85)
    spec = ExecutionSpec(goal="Shadow mode", modify=["packages/enforcement/src/x.js"])
    pack = {
        "repository_map": {
            "files": [{"file_path": "packages/enforcement/src/x.js", "role": "core"}],
            "symbols": [{"file_path": "packages/ref-sdk-node/src/index.js", "kind": "function"}],
        },
        "primary_evidence": [
            {
                "file_path": "packages/enforcement/src/x.js",
                "qualified_name": "shadow",
                "chunk_text": "function shadow() {}",
            }
        ],
        "definitions": [],
        "warnings": [],
    }
    text, kind = compose_contract(
        query="Shadow / audit-only enforcement mode",
        intent=intent,
        pack=pack,
        spec=spec,
        profile="digest",
    )
    assert kind == "implement_new"
    assert "packages/enforcement/src/x.js" in text


def test_implement_contract_has_ponytail() -> None:
    intent = TaskIntent(
        kind=TaskKind.IMPLEMENT_NEW,
        blast_radius=BlastRadius.MEDIUM,
        suggested_model_tier=ModelTier.BALANCED,
        confidence=0.8,
    )
    spec = ExecutionSpec(
        goal="Add compose API",
        create=["backend/app/api/routes/control.py"],
        modify=["backend/app/api/router.py"],
        done_when=["POST /control/compose works"],
    )
    text, kind = compose_contract(
        query="Add control compose endpoint",
        intent=intent,
        pack=_pack(),
        spec=spec,
    )
    assert kind == "implement_new"
    assert "Ponytail" in text or "PONYTAIL" in text
    assert "Caveman" in text or "terse" in text.lower() or "COMMUNICATION" in text
    assert "CREATE" in text
    assert "Do NOT treat" in text


def test_review_diff_flags_helpers() -> None:
    diff = """
diff --git a/foo.py b/foo.py
+++ b/new_helper_util.py
@@
+class HelperManager:
+    pass
"""
    result = review_diff(diff, max_files_hint=1)
    assert result.delete_candidates or result.warnings
    assert result.overbuild_score >= 0.0
