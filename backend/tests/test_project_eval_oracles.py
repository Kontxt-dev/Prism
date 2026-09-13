from app.project_eval.live import (
    cli_argv_allowed,
    oracle_from_tests,
    payload_kind,
)
from app.project_eval.live import tests_actually_ran as eval_tests_ran
from app.project_eval.shapes import extract_schema_probe_cases, package_bins, package_scripts


def test_hang_timeout_is_not_failed_and_not_a_run():
    findings, note = oracle_from_tests(
        {"ok": False, "timed_out": True, "kind": "timeout", "stdout": "", "stderr": ""},
        ["a.py"],
    )
    assert note == "timeout"
    assert findings == []
    assert eval_tests_ran(note) is False


def test_hang_with_indexed_path_fails():
    findings, note = oracle_from_tests(
        {
            "ok": False,
            "timed_out": True,
            "kind": "timeout",
            "stdout": "a.py:12",
            "stderr": "",
        },
        ["a.py"],
    )
    assert note == "timeout"
    assert findings
    assert findings[0].live_source == "hang"
    assert findings[0].verdict == "fail"


def test_pytest_empty_not_a_run():
    findings, note = oracle_from_tests(
        {"ok": False, "exit_code": 5, "kind": "fail", "empty_suite": True, "stdout": "no tests ran"},
        ["a.py"],
    )
    assert note == "collected_empty"
    assert findings == []
    assert eval_tests_ran(note) is False


def test_failed_unmapped_not_a_run():
    findings, note = oracle_from_tests(
        {"ok": False, "kind": "fail", "stdout": "boom", "stderr": ""},
        ["a.py"],
    )
    assert note == "failed_unmapped"
    assert findings == []
    assert eval_tests_ran("failed_unmapped") is False


def test_cli_never_allows_npm_start():
    assert cli_argv_allowed(["npm", "run", "start"]) is False
    assert cli_argv_allowed(["npm", "start"]) is False
    assert cli_argv_allowed(["node", "cli.js"]) is True


def test_package_scripts_skip_start_key_not_required():
    scripts = package_scripts({"package.json": '{"scripts": {"start": "next start", "cli": "node bin.js"}}'})
    assert scripts.get("start") == "next start"
    assert scripts.get("cli") == "node bin.js"
    bins = package_bins({"package.json": '{"bin": {"tool": "./bin/tool.js"}}'})
    assert bins == ["./bin/tool.js"]


def test_yaml_openapi_get_cases():
    text = """
openapi: 3.0.0
servers:
  - url: http://127.0.0.1:8000
paths:
  /health:
    get:
      responses:
        "200":
          content:
            application/json:
              schema:
                type: object
                required: [ok]
"""
    cases = extract_schema_probe_cases({"openapi.yaml": text})
    assert cases
    assert cases[0]["url"].endswith("/health")
    assert cases[0]["schema"]["required"] == ["ok"]


def test_payload_kind_unknown_rpc():
    assert payload_kind({"unknown_rpc": True, "skipped": True}) == "unknown_rpc"
    assert payload_kind({"ok": True, "kind": "ok"}) == "ok"


def test_go_empty_suite_is_passed_empty_not_collected():
    findings, note = oracle_from_tests(
        {"ok": True, "kind": "ok", "empty_suite": True, "exit_code": 0, "hint": "go"},
        ["main.go"],
    )
    assert note == "passed_empty"
    assert findings == []
    assert eval_tests_ran(note) is False


def test_cli_timeout_is_unknown_not_fail():
    from app.project_eval.live import cli_timeout_unknown_draft

    draft = cli_timeout_unknown_draft("bin/cli.js")
    assert draft.verdict == "unknown"
    assert draft.live_source == "cli"


def test_eval_manifest_includes_yaml_openapi_not_compose():
    from app.project_eval.shapes import is_eval_manifest

    assert is_eval_manifest("docs/openapi.yaml")
    assert is_eval_manifest("swagger.yml")
    assert is_eval_manifest("Cargo.toml")
    assert not is_eval_manifest("docker-compose.yml")
    assert not is_eval_manifest("README.md")


def test_select_eval_manifests_prefers_openapi_over_nested_packages():
    from app.project_eval.shapes import select_eval_manifests

    paths = [f"packages/pkg{i}/package.json" for i in range(50)]
    paths.append("docs/openapi.yaml")
    paths.append("go.mod")
    picked = select_eval_manifests(paths, limit=40)
    assert "docs/openapi.yaml" in picked
    assert "go.mod" in picked
    assert picked[0] == "docs/openapi.yaml"


def test_eval_settings_hash_changes_with_cli_timeout(monkeypatch):
    from app.config import settings
    from app.project_eval.coordinator import eval_settings_hash

    before = eval_settings_hash()
    monkeypatch.setattr(settings, "project_eval_cli_timeout_sec", settings.project_eval_cli_timeout_sec + 7)
    assert eval_settings_hash() != before


def test_reproducer_unique_constraint_declared():
    from app.db.models.project_eval import ProjectEvalReproducer

    names = {c.name for c in ProjectEvalReproducer.__table__.constraints if c.name}
    assert "uq_project_eval_reproducers_sha" in names
