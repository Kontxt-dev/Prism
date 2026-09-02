import re

import pytest

from app.work.adapters.jira.normalizer import JiraNormalizer
from app.work.enricher import WorkEnricher
from app.work.linker.explicit import ExplicitLinker
from app.work.linker_calibration import LinkerCalibrationService, _DEFAULT_SOURCE_MULTIPLIERS
from app.work.permissions import PermissionFilter
from app.work.recall.anchor import AnchorResolver, _IN_PROGRESS_STATUSES
from app.work.recall.ranker import ContextRanker


def test_explicit_linker_extracts_file_paths():
    linker = ExplicitLinker()
    paths = linker.extract_file_paths("Update backend/payments/client.py and tests")
    assert "backend/payments/client.py" in paths


def test_explicit_linker_extracts_issue_keys():
    linker = ExplicitLinker()
    keys = linker.extract_issue_keys("Fix PAY-142 related to AUTH-9")
    assert "PAY-142" in keys
    assert "AUTH-9" in keys


def test_jira_normalizer_extracts_issue_keys_case_insensitive():
    keys = JiraNormalizer.extract_issue_keys("see pay-142 details")
    assert "pay-142" in keys or "PAY-142" in keys


@pytest.mark.asyncio
async def test_enricher_detects_thin_ticket():
    enricher = WorkEnricher()
    derived = await enricher.enrich(
        title="Add retry", body_raw="implement retry", metadata_json={}
    )
    assert derived.get("thin_ticket") is True
    assert derived.get("intent_type") in {"feature", "bug", "refactor", "spike"}


@pytest.mark.asyncio
async def test_enricher_uses_comments():
    enricher = WorkEnricher()
    derived = await enricher.enrich(
        title="Add retry",
        body_raw="implement",
        metadata_json={},
        comments=["Use existing Stripe retry pattern in payments/client.py"],
    )
    assert derived.get("comment_count") == 1
    assert "payments/client.py" in (derived.get("entities_mentioned") or [])


def test_permission_filter_project_visibility():
    from types import SimpleNamespace

    entity = SimpleNamespace(
        permission_snapshot_json={"visibility": "project"},
        metadata_json={},
        external_id="jira:PAY-1",
    )
    assert PermissionFilter().can_view(entity, user_id="any-user") is True


def test_permission_filter_restricted_denies_unknown_user():
    from types import SimpleNamespace

    entity = SimpleNamespace(
        permission_snapshot_json={
            "visibility": "restricted",
            "allowed_users": ["user-a"],
        },
        metadata_json={"issue_key": "PAY-1"},
        external_id="jira:PAY-1",
    )
    assert PermissionFilter().can_view(entity, user_id="user-b") is False


def test_ranker_detects_contradictions():
    ranker = ContextRanker()
    derived = {
        "scope_boundaries": {"out": ["Do not change payments module"]},
        "decisions": [],
    }
    claims = [{"claim": "Likely code target: payments/client.py in backend/payments/client.py:10"}]
    contradictions = ranker.detect_contradictions(derived, claims)
    assert len(contradictions) >= 1


def test_ranker_local_ahead_boost():
    ranker = ContextRanker()
    targets = [
        {"file_path": "src/a.py", "confidence": 0.7, "source": "semantic"},
        {"file_path": "src/b.py", "confidence": 0.75, "source": "semantic"},
    ]
    ranked = ranker.rank_code_targets(targets, local_ahead_paths={"src/a.py"})
    assert ranked[0]["file_path"] == "src/a.py"


def test_ranker_applies_source_calibration():
    ranker = ContextRanker()
    targets = [
        {"file_path": "a.py", "confidence": 0.8, "source": "semantic"},
        {"file_path": "b.py", "confidence": 0.75, "source": "explicit"},
    ]
    ranked = ranker.rank_code_targets(
        targets,
        source_multipliers={"semantic": 0.5, "explicit": 1.0},
    )
    assert ranked[0]["source"] == "explicit"


def test_anchor_fts_query_builder():
    resolver = AnchorResolver.__new__(AnchorResolver)
    query = resolver._to_fts_query("fix payment retry bug")
    assert "payment" in query
    assert "retry" in query


def test_calibration_default_multipliers_exist():
    assert "semantic" in _DEFAULT_SOURCE_MULTIPLIERS
    assert "explicit" in _DEFAULT_SOURCE_MULTIPLIERS
    assert _DEFAULT_SOURCE_MULTIPLIERS["historical"] >= 0.9


def test_sprint_extraction_uses_field_id_only():
    from app.work.adapters.jira.normalizer import _extract_sprints

    fields = {
        "customfield_10020": [
            {"id": 1, "name": "Sprint 42", "state": "active"},
        ],
        "customfield_20000": [{"name": "Payments"}],
    }
    sprints = _extract_sprints(fields, sprint_field_id="customfield_10020")
    assert len(sprints) == 1
    assert sprints[0]["name"] == "Sprint 42"
    assert sprints[0]["active"] is True


def test_sprint_extraction_fallback_requires_sprint_shape():
    from app.work.adapters.jira.normalizer import _extract_sprints

    fields = {
        "customfield_10020": [{"id": 9, "name": "Sprint 9", "state": "closed"}],
        "customfield_20000": [{"name": "Payments"}],
    }
    sprints = _extract_sprints(fields)
    assert len(sprints) == 1
    assert sprints[0]["name"] == "Sprint 9"


def test_test_path_detection_and_mirrors():
    from app.intelligence.test_paths import guess_mirror_test_paths, is_test_file

    assert is_test_file("tests/unit/test_user.py")
    assert is_test_file("src/__tests__/user.test.ts")
    assert is_test_file("src/routes/connector/test_AppsFlyer.tsx")
    assert not is_test_file("src/app/user.py")
    mirrors = guess_mirror_test_paths("src/app/user_service.py")
    assert "tests/src/app/test_user_service.py" in mirrors or "tests/src/app/user_service_test.py" in mirrors


def test_ticket_pattern_cache_roundtrip():
    from app.intelligence.store import IntelligenceStore
    from app.work.ticket_pattern_cache import TicketPatternCache
    import tempfile
    from pathlib import Path

    with tempfile.TemporaryDirectory() as tmp:
        store = IntelligenceStore(Path(tmp) / "intel.db")
        cache = TicketPatternCache(store)
        cache.record_targets(
            "proj-1",
            "payment retry stripe",
            [{"to_target_type": "code_file", "to_target_id": "payments/client.py", "confidence": 0.9}],
        )
        hits = cache.lookup("proj-1", "stripe payment retry issue")
        assert len(hits) == 1
        assert hits[0]["to_target_id"] == "payments/client.py"


def test_in_progress_statuses_include_open():
    assert "open" in _IN_PROGRESS_STATUSES


def test_normalizer_parse_status_history():
    normalizer = JiraNormalizer()
    history = normalizer.parse_status_history(
        {
            "histories": [
                {
                    "author": {"displayName": "Alice"},
                    "created": "2026-01-01T10:00:00.000+0000",
                    "items": [
                        {"field": "status", "fromString": "Open", "toString": "In Progress"}
                    ],
                }
            ]
        }
    )
    assert len(history) == 1
    assert history[0]["to"] == "In Progress"
