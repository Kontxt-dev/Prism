from app.project_eval.merge import (
    apply_known_open,
    apply_regression,
    cache_key_matches,
    eval_cache_eligible,
    merge_findings,
)
from app.project_eval.schemas import EvidenceSpan, FindingDraft


def _draft(fp, verdict="fail", title="t"):
    return FindingDraft(
        title=title,
        body="b",
        severity="medium",
        area="honesty",
        verdict=verdict,
        how_to_verify="v",
        candidate_kind="error_handler",
        fingerprint=fp,
        evidence=[EvidenceSpan(path="a.py", start_line=1, end_line=1, snippet="x")],
    )


def test_merge_dedupes_fingerprint():
    a = _draft("aaa", title="one")
    b = _draft("aaa", title="two")
    merged = merge_findings([a, b])
    assert len(merged) == 1


def test_false_positive_suppresses():
    kept = apply_known_open(
        [_draft("fp1")],
        published_fingerprints={"fp1"},
        triage_by_fp={"fp1": "false_positive"},
    )
    assert kept == []


def test_known_open_vs_new():
    kept = apply_known_open(
        [_draft("fp1"), _draft("fp2")],
        published_fingerprints={"fp1"},
        triage_by_fp={},
    )
    by = {d.fingerprint: d.regression for d in kept}
    assert by["fp1"] == "known_open"
    drafts, resolved = apply_regression(kept, previous_open={"fp3"})
    assert "fp3" in resolved
    assert {d.fingerprint: d.regression for d in drafts}["fp2"] == "new"


def test_cache_hit_identical_snapshot():
    assert cache_key_matches(
        index_generation=3,
        overlay_merkle="abc",
        changed_paths=None,
        settings_hash="s",
        other={
            "index_generation": 3,
            "overlay_merkle": "abc",
            "summary": {"settings_hash": "s"},
        },
    )
    assert not cache_key_matches(
        index_generation=3,
        overlay_merkle="abc",
        changed_paths=["a.py"],
        settings_hash="s",
        other={
            "index_generation": 3,
            "overlay_merkle": "abc",
            "changed_paths": ["b.py"],
            "summary": {"settings_hash": "s"},
        },
    )
    assert not cache_key_matches(
        index_generation=3,
        overlay_merkle="abc",
        changed_paths=None,
        settings_hash="s",
        path_prefixes=["src"],
        other={
            "index_generation": 3,
            "overlay_merkle": "abc",
            "path_prefixes": ["lib"],
            "summary": {"settings_hash": "s"},
        },
    )
    assert not cache_key_matches(
        index_generation=3,
        overlay_merkle="abc",
        changed_paths=None,
        settings_hash="s",
        base_ref="main",
        other={
            "index_generation": 3,
            "overlay_merkle": "abc",
            "base_ref": "develop",
            "summary": {"settings_hash": "s"},
        },
    )


def test_merge_stamps_oracle_without_pre_fingerprint():
    draft = FindingDraft(
        title="HTTP oracle failed (500)",
        body="connected then 500",
        severity="critical",
        area="live",
        verdict="fail",
        how_to_verify="hit it",
        candidate_kind="http_entrypoint",
        fingerprint=None,
        evidence=[EvidenceSpan(path="app.py", start_line=1, end_line=1, snippet="")],
        signal="oracle",
    )
    merged = merge_findings([draft])
    assert len(merged) == 1
    assert merged[0].fingerprint


def test_eval_cache_skips_my_changes_without_overlay():
    assert eval_cache_eligible(scope="my_changes", overlay_id=None) is False
    assert eval_cache_eligible(scope="my_changes", overlay_id="ov") is True
    assert eval_cache_eligible(scope="entire_project", overlay_id=None) is True
