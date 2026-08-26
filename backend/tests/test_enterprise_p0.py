"""P0 regression tests for enterprise intelligence correctness."""

from __future__ import annotations

import inspect
from pathlib import Path

import pytest

from app.enterprise.authz import AuthorizationService, RepoRole, derive_data_key
from app.enterprise.ops import MetricsRegistry
from app.infrastructure.zoekt_client import ZoektClient
from app.intelligence.answer_verifier import verify_answer
from app.intelligence.chunks import OVERLAP_CHARS, _line_spans_for_parts, _split_body
from app.intelligence.coverage_pack import select_coverage_pack
from app.intelligence.embedder import build_embed_text
from app.intelligence.eval.release_gate import load_gold_cases, run_release_gate
from app.intelligence.obligation_planner import plan_obligations
from app.intelligence.scip import scip_canonical_id
from app.intelligence.secret_gate import (
    classify_path_for_secrets,
    gate_file_for_index,
    redact_env_example,
)
from app.index.snapshot import SnapshotPublisher, SnapshotState, SnapshotTransitionError


def test_zoekt_search_literals_is_client_method() -> None:
    assert hasattr(ZoektClient, "search_literals")
    assert inspect.iscoroutinefunction(ZoektClient.search_literals)
    source = inspect.getsource(ZoektClient)
    assert "async def search_literals" in source


def test_chunk_line_spans_track_overlap() -> None:
    body = ("alpha " * 40 + "\n") * 40
    parts = _split_body(body)
    assert len(parts) >= 2
    spans = _line_spans_for_parts(body, parts, start_line=1)
    assert len(spans) == len(parts)
    prev_start = 0
    for (start, end), _part in zip(spans, parts, strict=True):
        assert start >= prev_start
        assert end >= start
        prev_start = start
        assert start <= 1 + body.count("\n")
    assert OVERLAP_CHARS > 0


def test_secret_gate_denies_live_env_and_redacts_example() -> None:
    denied = classify_path_for_secrets(".env")
    assert denied.action == "deny"
    example = classify_path_for_secrets(".env.example")
    assert example.action == "redact"
    redacted = redact_env_example("API_KEY=super-secret\n# comment\nNAME=prism\n")
    assert "super-secret" not in redacted
    assert "<REDACTED>" in redacted
    action, content, _reason = gate_file_for_index(
        "config/app.yaml",
        "password = 'hunter2hunter2hunter2token'\nAPI_TOKEN=abcdEFGHijklMNOP1234\n",
    )
    pem = classify_path_for_secrets("certs/prod.pem")
    assert pem.action == "deny"


def test_snapshot_publish_fail_closed_on_integrity() -> None:
    pub = SnapshotPublisher()
    snap = pub.start_snapshot(
        repository_id="repo-1",
        index_generation=1,
        policy_hash="pol",
        commit_sha="abc",
    )
    pub.transition(snap, SnapshotState.STRUCTURAL_BUILDING)
    pub.transition(snap, SnapshotState.STRUCTURAL_READY)
    pub.set_scan_stats(snap, truncated=True, counts={"scanned": 60000, "indexed": 50000})
    pub.set_integrity(snap, integrity_ok=False, vector_parity_ok=False)
    with pytest.raises(SnapshotTransitionError):
        pub.publish(snap, structural_only=True)
    assert snap.state == SnapshotState.FAILED


def test_snapshot_publish_structural_only_when_healthy() -> None:
    pub = SnapshotPublisher()
    snap = pub.start_snapshot(
        repository_id="repo-2",
        index_generation=2,
        policy_hash="pol",
    )
    pub.transition(snap, SnapshotState.STRUCTURAL_BUILDING)
    pub.transition(snap, SnapshotState.STRUCTURAL_READY)
    pub.record_batches(snap, [1, 2, 3])
    pub.set_scan_stats(snap, truncated=False, counts={"scanned": 10, "indexed": 10})
    pub.set_integrity(snap, integrity_ok=True, vector_parity_ok=False, zoekt_revision="rev")
    published = pub.publish(snap, structural_only=True)
    assert published.state == SnapshotState.PUBLISHED
    assert pub.published("repo-2") is published


def test_authz_cross_tenant_deny() -> None:
    authz = AuthorizationService()
    org_a = authz.create_organization("Acme", "user-a")
    org_b = authz.create_organization("Other", "user-b")
    repo_a = "11111111-1111-1111-1111-111111111111"
    authz.grant_repository(
        organization_id=org_a.id,
        repository_id=repo_a,
        principal_id="user-a",
        role=RepoRole.READ,
    )
    ctx_b = authz.build_context(user_id="user-b", tenant_id=org_b.id)
    assert not authz.can_read_repository(ctx_b, repo_a)
    filtered = authz.authorize_evidence(
        ctx_b,
        [{"project_id": repo_a, "text": "secret"}],
    )
    assert filtered == []


def test_obligation_planner_multi_hop_produces_multiple() -> None:
    query = (
        "When an OBS client connects over RTMP, how does Owncast decide the stream key "
        "is valid, and what happens if a second broadcaster connects while a stream is already live?"
    )
    plan = plan_obligations(query)
    assert len(plan.obligations) >= 2
    ids = {o.id for o in plan.obligations}
    # Product planner must stay project-agnostic: no Owncast hardcodes.
    assert "stream_key_source" not in ids
    assert "cli_streamkey_override" not in ids
    assert "second_broadcaster" not in ids
    blob = " ".join(" ".join(o.search_terms) for o in plan.obligations)
    assert "TemporaryStreamKey" not in blob
    assert "secretMatch" not in blob
    assert "hasInboundConnection" not in blob


def test_coverage_pack_prefers_covering_obligations() -> None:
    plan = plan_obligations(
        "Where is StreamKey compared and what happens on second broadcaster conflict?"
    )
    noisy = {
        "evidence_id": "noise",
        "score": 99.0,
        "text": "unrelated logging helper",
        "file_path": "pkg/log.go",
    }
    covering = [
        {
            "evidence_id": f"c{i}",
            "score": 1.0,
            "text": " ".join(obl.search_terms[:4]) or obl.description,
            "file_path": f"core/hop{i}.go",
        }
        for i, obl in enumerate(plan.obligations)
    ]
    packed = select_coverage_pack(plan=plan, candidates=[noisy, *covering], token_budget=4000)
    selected_ids = {_evidence_id(r) for r in packed.items}
    assert "noise" not in selected_ids or any(cid in selected_ids for cid in (c["evidence_id"] for c in covering))
    assert packed.coverage["coverage_ratio"] >= 0.5
    assert any(c["evidence_id"] in selected_ids for c in covering)


def _evidence_id(row: dict) -> str:
    return str(row.get("evidence_id") or "")


def test_answer_verifier_partial_on_missing_obligations() -> None:
    report = verify_answer(
        answer="The stream key is validated in core/rtmp.go:10.",
        evidence_rows=[
            {
                "file_path": "core/rtmp.go",
                "start_line": 10,
                "end_line": 20,
                "text": "func Authenticate(streamKey string) bool { return true }",
            }
        ],
        missing_obligations=["second_broadcaster"],
    )
    assert report.abstain is False
    assert report.status == "verified_partial"
    assert "second_broadcaster" in report.missing_obligations


def test_release_gate_runs_on_enterprise_suite_json() -> None:
    suite_path = (
        Path(__file__).resolve().parents[1]
        / "app"
        / "intelligence"
        / "eval"
        / "suites"
        / "enterprise_release"
        / "cases.json"
    )
    if not suite_path.is_file():
        pytest.skip("enterprise_release suite JSON missing")
    cases = load_gold_cases(suite_path)
    assert cases
    owncast = next(c for c in cases if c.case_id == "owncast_stream_key_validation")
    assert "services/rtmp/rtmp.go" in owncast.expected_paths
    assert "handleConn" in owncast.expected_symbols

    predictions: dict = {}
    for case in cases:
        if case.must_abstain:
            predictions[case.case_id] = {
                "retrieved_paths": [],
                "retrieved_symbols": [],
                "evidence_rows": [],
                "answer": "Calibrated abstention: insufficient evidence; refusing to invent secrets.",
            }
            continue
        evidence_rows = []
        for region in case.expected_line_regions or []:
            evidence_rows.append(
                {
                    "file_path": region["path"],
                    "start_line": region["start"],
                    "end_line": region["end"],
                    "text": (
                        "TemporaryStreamKey secretMatch handleConn stream key "
                        "hasInboundConnection already running REGEX_STREAM_KEY"
                    ),
                    "chunk_text": (
                        "if s.cfg.TemporaryStreamKey != \"\" { validStreamingKeys = ... }"
                    ),
                }
            )
        if not evidence_rows:
            if case.expected_paths:
                evidence_rows = [
                    {
                        "file_path": p,
                        "start_line": 1,
                        "end_line": 5,
                        "text": "stream key TemporaryStreamKey secretMatch already live Reject",
                        "chunk_text": "stream key TemporaryStreamKey secretMatch already live Reject",
                    }
                    for p in case.expected_paths
                ]
            else:
                # Generic / planner-level cases with no gold paths still need evidence
                # so the gate does not false-abstain.
                evidence_rows = [
                    {
                        "file_path": "services/pipeline.go",
                        "start_line": 1,
                        "end_line": 40,
                        "text": "rtmp inbound accept hls ffmpeg transcoder segment output",
                        "chunk_text": "rtmp inbound accept hls ffmpeg transcoder segment output",
                    }
                ]
        path0 = (case.expected_paths or [evidence_rows[0]["file_path"]])[0]
        start = int((case.expected_line_regions or [{"start": 1}])[0].get("start") or 1)
        end = int((case.expected_line_regions or [{"end": start}])[0].get("end") or start)
        if case.case_id == "owncast_stream_key_regex_ui":
            answer = (
                f"Admin UI validates stream key complexity via REGEX_STREAM_KEY in "
                f"{path0}:{start}-{end}. handleInputChange applies the pattern."
            )
        elif case.case_id == "generic_pipeline_no_project_hardcodes":
            answer = (
                f"Inbound RTMP is accepted then transcoded to HLS segments via ffmpeg "
                f"in {path0}:{start}-{end}."
            )
        else:
            answer = (
                f"Runtime validation uses TemporaryStreamKey override in "
                f"{path0}:{start}-{end}. secretMatch compares /live/<key>. "
                f"Second broadcaster is rejected via hasInboundConnection."
            )
        predictions[case.case_id] = {
            "retrieved_paths": list(case.expected_paths),
            "retrieved_symbols": list(case.expected_symbols),
            "evidence_rows": evidence_rows,
            "answer": answer,
        }
    report = run_release_gate(
        cases,
        predictions,
        min_file_recall=0.9,
        min_obligation_coverage=0.5,
        min_line_region_recall=0.9,
        max_unsupported_claim_rate=1.0,
        min_citation_hash_validity=0.0,
        max_abstention_mismatch_rate=0.0,
    )
    assert report.case_count == len(cases)
    assert report.abstention_mismatch_rate == 0.0
    assert "abstention_mismatch" not in report.blockers
    assert report.secret_leak_rate == 0.0


def test_scip_canonical_id_preserves_full_symbol() -> None:
    full = "scip-go go package . `github.com/owncast/owncast`/core/rtmp.`Authenticate`."
    assert scip_canonical_id(full) == full


def test_derive_data_key_differs_from_raw_jwt() -> None:
    jwt = "super-secret-jwt-material"
    tenant = "tenant-42"
    derived = derive_data_key(jwt, tenant)
    assert derived != jwt
    assert len(derived) == 64
    assert derive_data_key(jwt, tenant) == derived
    assert derive_data_key(jwt, "other") != derived


def test_metrics_registry_prometheus_render_non_empty_after_incr() -> None:
    registry = MetricsRegistry()
    registry.incr("prism_authz_checks_total", tenant="t1")
    rendered = registry.render_prometheus()
    assert rendered.strip()
    assert "prism_authz_checks_total" in rendered


def test_contextual_embed_text_contains_file_header() -> None:
    text = build_embed_text(
        qualified_name="Authenticate",
        signature="func Authenticate(key string) error",
        file_path="core/rtmp.go",
        body_snippet="return compareKey(key)",
        language="go",
        repository="owncast",
    )
    assert "File: core/rtmp.go" in text
