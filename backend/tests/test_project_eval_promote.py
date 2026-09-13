from app.project_eval.schemas import EvidenceSpan, FindingDraft
from app.project_eval.verify import apply_fail_promotion, cite_or_drop
from app.project_eval.live import body_matches_schema, is_loopback_url, oracle_from_http


def test_llm_only_fail_without_validator_is_unknown():
    verdict, signal = apply_fail_promotion(
        specialist_verdict="fail",
        validator_verdict=None,
        specialist_window_ok=True,
        validator_window_ok=False,
        oracle_fail=False,
    )
    assert verdict == "unknown"
    assert signal is None


def test_elided_snippet_cannot_fail():
    draft = FindingDraft(
        title="x",
        body="y",
        severity="high",
        area="honesty",
        verdict="fail",
        how_to_verify="z",
        candidate_kind="error_handler",
        evidence=[EvidenceSpan(path="a.py", start_line=1, end_line=2, snippet="def f() ...")],
    )
    out = cite_or_drop(
        draft,
        source_by_path={"a.py": "def f():\n    pass\n"},
        specialist_verdict="fail",
        validator_verdict="fail",
    )
    assert out is None


def test_connection_refused_not_fail():
    verdict, _ = apply_fail_promotion(
        specialist_verdict="fail",
        validator_verdict="fail",
        specialist_window_ok=True,
        validator_window_ok=True,
        oracle_fail=False,
        connection_refused=True,
    )
    assert verdict == "unknown"


def test_http_500_after_connect_fail():
    finding = oracle_from_http({"connected": True, "status": 500}, "app.py")
    assert finding is not None
    assert finding.verdict == "fail"
    assert finding.signal == "oracle"
    none = oracle_from_http({"connected": False, "refused": True, "status": 0}, "app.py")
    assert none is None


def test_skipped_tests_are_not_a_pass():
    from app.project_eval.live import oracle_from_tests, tests_actually_ran

    findings, note = oracle_from_tests({"ok": True, "skipped": True}, ["a.py"])
    assert findings == []
    assert note == "skipped"
    assert tests_actually_ran("collected") is False
    assert tests_actually_ran("skipped") is False
    assert tests_actually_ran("passed") is True
    assert tests_actually_ran("failed") is True
    assert tests_actually_ran("failed_unmapped") is False
    assert tests_actually_ran("timeout") is False
    assert tests_actually_ran("collected_empty") is False
    assert tests_actually_ran("passed_empty") is False


def test_equivalent_mutant_unknown():
    verdict, signal = apply_fail_promotion(
        specialist_verdict="fail",
        validator_verdict="fail",
        specialist_window_ok=True,
        validator_window_ok=True,
        oracle_fail=False,
        mutation_survivor=True,
        emd="equivalent",
    )
    assert verdict == "unknown"
    assert signal is None


def test_not_equivalent_survivor_fail():
    verdict, signal = apply_fail_promotion(
        specialist_verdict="fail",
        validator_verdict="fail",
        specialist_window_ok=True,
        validator_window_ok=True,
        oracle_fail=False,
        mutation_survivor=True,
        emd="not_equivalent",
    )
    assert verdict == "fail"
    assert signal == "mutation"


def test_nits_dropped():
    verdict, _ = apply_fail_promotion(
        specialist_verdict="fail",
        validator_verdict="fail",
        specialist_window_ok=True,
        validator_window_ok=True,
        oracle_fail=False,
        is_nit=True,
    )
    assert verdict == "unknown"


def test_loopback_allow_public_deny():
    assert is_loopback_url("http://127.0.0.1:8000/x")
    assert is_loopback_url("http://localhost/x")
    assert not is_loopback_url("http://8.8.8.8/")
    assert not is_loopback_url("http://0.0.0.0/")


def test_openapi_schema_required_keys():
    assert body_matches_schema('{"id": 1}', {"type": "object", "required": ["id"]}) is True
    assert body_matches_schema("{}", {"type": "object", "required": ["id"]}) is False
    assert body_matches_schema("not-json", {"type": "object"}) is False
    assert body_matches_schema("{}", None) is None
