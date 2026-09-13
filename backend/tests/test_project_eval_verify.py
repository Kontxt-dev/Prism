from app.project_eval.schemas import EvidenceSpan, FindingDraft
from app.project_eval.verify import cite_or_drop, fingerprint, strip_secrets


def test_no_span_dropped():
    draft = FindingDraft(
        title="x",
        body="y",
        severity="low",
        area="honesty",
        verdict="fail",
        how_to_verify="look",
        evidence=[],
        candidate_kind="error_handler",
    )
    assert cite_or_drop(draft, source_by_path={}, specialist_verdict="fail", validator_verdict="fail") is None


def test_fingerprint_stable_across_title():
    a = fingerprint(
        area="honesty",
        path="src/a.py",
        symbol_qname="foo",
        candidate_kind="error_handler",
        start_byte=10,
        start_line=3,
    )
    b = fingerprint(
        area="honesty",
        path="src/a.py",
        symbol_qname="foo",
        candidate_kind="error_handler",
        start_byte=10,
        start_line=99,
    )
    assert a == b
    c = fingerprint(
        area="honesty",
        path="src/a.py",
        symbol_qname="foo",
        candidate_kind="empty_body",
        start_byte=10,
        start_line=3,
    )
    assert a != c


def test_secrets_stripped():
    text = "-----BEGIN RSA PRIVATE KEY-----\nabc\n-----END RSA PRIVATE KEY-----"
    assert "PRIVATE KEY" not in strip_secrets(text) or strip_secrets(text) == "<REDACTED_PRIVATE_KEY>"
    assert strip_secrets(text) == "<REDACTED_PRIVATE_KEY>"


def test_reread_replaces_snippet():
    source = "def f():\n    pass\n"
    draft = FindingDraft(
        title="empty",
        body="body",
        severity="medium",
        area="honesty",
        verdict="fail",
        candidate_kind="empty_body",
        how_to_verify="read it",
        evidence=[EvidenceSpan(path="a.py", start_line=1, end_line=2, snippet="wrong")],
    )
    out = cite_or_drop(
        draft,
        source_by_path={"a.py": source},
        specialist_verdict="fail",
        validator_verdict="fail",
    )
    assert out is None  # claimed snippet not in window
    draft2 = FindingDraft(
        title="empty",
        body="body",
        severity="medium",
        area="honesty",
        verdict="fail",
        candidate_kind="empty_body",
        how_to_verify="read it",
        evidence=[EvidenceSpan(path="a.py", start_line=1, end_line=2, snippet="def f():")],
    )
    kept = cite_or_drop(
        draft2,
        source_by_path={"a.py": source},
        specialist_verdict="fail",
        validator_verdict="fail",
    )
    assert kept is not None
    assert "def f():" in kept.evidence[0].snippet


def test_oracle_kept_without_source_window():
    draft = FindingDraft(
        title="Typecheck failed at a.py:3",
        body="compiler said so",
        severity="high",
        area="live",
        verdict="fail",
        how_to_verify="re-run typecheck",
        candidate_kind="stack_frame",
        evidence=[EvidenceSpan(path="a.py", start_line=3, end_line=3, snippet="")],
    )
    kept = cite_or_drop(
        draft,
        source_by_path={},
        specialist_verdict="fail",
        validator_verdict="fail",
        oracle_fail=True,
    )
    assert kept is not None
    assert kept.fingerprint
    assert kept.verdict == "fail"
    assert kept.signal == "oracle"
    assert kept.evidence[0].path == "a.py"
    assert kept.evidence[0].start_line == 3
