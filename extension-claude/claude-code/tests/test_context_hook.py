"""Unit tests for prism_context_hook.py's context events and usage dedup.

    python -m unittest discover -s extension-claude/claude-code/tests
"""

from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_MODULE_PATH = Path(__file__).resolve().parents[1] / "prism_context_hook.py"
_spec = importlib.util.spec_from_file_location("prism_context_hook", _MODULE_PATH)
hook = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = hook
_spec.loader.exec_module(hook)  # type: ignore[union-attr]

CONFIG = {"api_base": "http://localhost:8000", "device_token": "tok"}


class _HookTestCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.repo = self.tmp / "shop"
        self.repo.mkdir()
        for name, value in {
            "STATE_DIR": self.tmp / "state",
            "KNOWN_PROJECTS_CACHE_PATH": self.tmp / "state" / "_known.json",
            "MCP_SERVER_PATH": self.tmp / "prism_mcp.py",
        }.items():
            patcher = mock.patch.object(hook, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        indexed = mock.patch.object(hook, "is_project_indexed", return_value=True)
        indexed.start()
        self.addCleanup(indexed.stop)

    def run_event(self, event: str, **payload) -> dict | None:
        payload = {"hook_event_name": event, "session_id": "s1", "cwd": str(self.repo), **payload}
        with mock.patch("sys.stdout") as out:
            handler = {
                "SessionStart": hook.handle_session_start,
                "UserPromptSubmit": hook.handle_user_prompt,
                "PreCompact": hook.handle_pre_compact,
            }[event]
            handler(payload, CONFIG)
        written = "".join(c.args[0] for c in out.write.call_args_list)
        return json.loads(written)["hookSpecificOutput"]["additionalContext"] if written.strip() else None

    def set_branch(self, branch: str) -> None:
        (self.repo / ".git").mkdir(exist_ok=True)
        (self.repo / ".git" / "HEAD").write_text(f"ref: refs/heads/{branch}\n", encoding="utf-8")


class ApiBaseTests(unittest.TestCase):
    def test_localhost_is_pinned_to_ipv4(self) -> None:
        self.assertEqual(hook._ipv4_loopback("http://localhost:8000"), "http://127.0.0.1:8000")
        self.assertEqual(hook._ipv4_loopback("http://localhost/"), "http://127.0.0.1/")
        self.assertEqual(hook._ipv4_loopback("https://prism.example.com"), "https://prism.example.com")


class TicketKeyTests(unittest.TestCase):
    def test_prompt_keys_are_uppercase_and_skip_non_tickets(self) -> None:
        self.assertEqual(hook.ticket_keys_in_prompt("fix PAY-12 and PAY-12, see OPS-3; utf-8, UTF-8, RFC-7231"), ["PAY-12", "OPS-3"])

    def test_branch_key_is_case_insensitive(self) -> None:
        self.assertEqual(hook.ticket_key_from_branch("feat/pay-12-retry-charges"), "PAY-12")
        self.assertEqual(hook.ticket_key_from_branch("PAY-7"), "PAY-7")
        self.assertIsNone(hook.ticket_key_from_branch("release-2024"))
        self.assertIsNone(hook.ticket_key_from_branch("main"))
        self.assertIsNone(hook.ticket_key_from_branch(None))

    def test_current_branch_reads_head_and_worktrees(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "repo" / ".git").mkdir(parents=True)
            (root / "repo" / ".git" / "HEAD").write_text("ref: refs/heads/feat/PAY-1\n")
            (root / "repo" / "sub").mkdir()
            self.assertEqual(hook.current_branch(str(root / "repo" / "sub")), "feat/PAY-1")

            (root / "wt").mkdir()
            (root / "gitdir").mkdir()
            (root / "gitdir" / "HEAD").write_text("ref: refs/heads/fix/OPS-9\n")
            (root / "wt" / ".git").write_text(f"gitdir: {root / 'gitdir'}\n")
            self.assertEqual(hook.current_branch(str(root / "wt")), "fix/OPS-9")

            (root / "gitdir" / "HEAD").write_text("3f2a1b\n")  # detached
            self.assertIsNone(hook.current_branch(str(root / "wt")))


class SessionStartTests(_HookTestCase):
    def test_injects_branch_ticket_and_tools_note_without_broad_retrieval(self) -> None:
        hook.MCP_SERVER_PATH.write_text("")
        self.set_branch("feat/pay-12-retry")
        with mock.patch.object(hook, "api_request", return_value={"text": "# PAY-12: Retry"}) as api:
            ctx = self.run_event("SessionStart", source="startup")
        api.assert_called_once()
        self.assertEqual(api.call_args.args[1], "/api/v1/extension/work/ticket")
        self.assertEqual(api.call_args.kwargs["body"]["work_key"], "PAY-12")
        self.assertIn("mcp__prism__symbol", ctx)
        self.assertIn("mcp__prism__logs", ctx)
        self.assertIn(f"relative to {self.repo.resolve()}", ctx)  # Read needs absolute paths
        self.assertIn("# PAY-12: Retry", ctx)
        self.assertEqual(hook.load_state("s1")["tickets"], ["PAY-12"])

    def test_no_ticket_branch_and_no_mcp_means_silence(self) -> None:
        self.set_branch("main")
        with mock.patch.object(hook, "api_request") as api:
            self.assertIsNone(self.run_event("SessionStart", source="startup"))
        api.assert_not_called()

    def test_ticket_fetch_failure_fails_open(self) -> None:
        hook.MCP_SERVER_PATH.write_text("")
        self.set_branch("PAY-1")
        with mock.patch.object(hook, "api_request", side_effect=hook.urllib.error.URLError("down")):
            ctx = self.run_event("SessionStart", source="startup")
        self.assertIn("mcp__prism__", ctx)
        self.assertNotIn("PAY-1", ctx)


class UserPromptTests(_HookTestCase):
    """Hook routing goes through /extension/intent — tests mock that, not local regex."""

    @staticmethod
    def _intent(*, logs=False, metrics=False, code=True):
        return {
            "goal": "debug" if (logs or metrics) else "explain",
            "needs_logs": logs,
            "needs_metrics": metrics,
            "needs_code": code,
            "needs_tickets": False,
            "confidence": 0.9,
            "source": "heuristic",
        }

    def test_follow_ups_skip_retrieval(self) -> None:
        with mock.patch.object(hook, "api_request") as api:
            for prompt in ("yes", "continue.", "/compact", "ok go", "Thanks!"):
                self.assertIsNone(self.run_event("UserPromptSubmit", prompt=prompt), prompt)
        api.assert_not_called()

    def test_retrieval_runs_on_a_short_budget(self) -> None:
        def api(_base, path, **kw):
            if path.endswith("/intent"):
                return self._intent(code=True)
            if path.endswith("/context"):
                self.assertEqual(kw.get("timeout"), hook.PROMPT_CONTEXT_TIMEOUT_SECONDS)
                return {
                    "confidence": 0.9,
                    "symbols": [{"file_path": "cart.py", "lines": "1-9", "qualified_name": "checkout"}],
                }
            raise AssertionError(path)

        with mock.patch.object(hook, "api_request", side_effect=api):
            ctx = self.run_event("UserPromptSubmit", prompt="why does checkout double charge sometimes")
        self.assertIn("cart.py:1-9", ctx)

    def test_was_not_deleted_uses_backend_intent_not_local_regex(self) -> None:
        prompt = (
            "Task was not deleted when I called DELETE method on /task/{task_id}. "
            "Can you check?"
        )

        def api(_base, path, **kw):
            if path.endswith("/intent"):
                return self._intent(logs=True)
            if path.endswith("/work/logs"):
                return {
                    "log_events": [
                        {
                            "provider": "splunk",
                            "source": "live",
                            "level": "ERROR",
                            "service": "task-api",
                            "title": "delete NoneType",
                            "message": "'NoneType' object is not subscriptable",
                            "top_file": "main.py",
                        }
                    ]
                }
            raise AssertionError(f"logs intent must not call {path}")

        with mock.patch.object(hook, "api_request", side_effect=api):
            ctx = self.run_event("UserPromptSubmit", prompt=prompt)
        self.assertIn("RUNTIME EVIDENCE", ctx)
        self.assertIn("NoneType", ctx)

    def test_runtime_ask_hits_logs_first_not_slow_context(self) -> None:
        def api(_base, path, **kw):
            if path.endswith("/intent"):
                return self._intent(logs=True)
            if path.endswith("/work/logs"):
                self.assertEqual(kw.get("timeout"), hook.PROMPT_LOGS_TIMEOUT_SECONDS)
                return {
                    "log_events": [
                        {
                            "provider": "splunk",
                            "source": "live",
                            "level": "ERROR",
                            "service": "task-api",
                            "title": "KeyError change_log",
                            "message": "KeyError: 'change_log'",
                            "top_file": "main.py",
                            "status_code": "500",
                            "route": "/tasks/1",
                        }
                    ]
                }
            raise AssertionError(f"logs intent must not call {path}")

        with mock.patch.object(hook, "api_request", side_effect=api):
            ctx = self.run_event(
                "UserPromptSubmit",
                prompt="I was trying to update a task with id 1. I am not able to update. Can you tell why?",
            )
        self.assertIsNotNone(ctx)
        self.assertIn("RUNTIME EVIDENCE", ctx)
        self.assertIn("KeyError: 'change_log'", ctx)
        self.assertNotIn("Relevant code", ctx)
        hook.MCP_SERVER_PATH.write_text("")
        self.assertIn("mcp__prism__logs", hook.tools_note("shop", str(self.repo.resolve())) or "")
        self.assertIn("mcp__prism__metrics", hook.tools_note("shop", str(self.repo.resolve())) or "")

    def test_metrics_dashboard_inventory_injects_live_metrics(self) -> None:
        def api(_base, path, **kw):
            if path.endswith("/intent"):
                return self._intent(metrics=True, code=True)
            if path.endswith("/work/metrics"):
                return {
                    "metrics": {
                        "status": "dashboard_digest",
                        "provider": "grafana",
                        "dashboards": [
                            {
                                "uid": "fastapi-observability",
                                "title": "FastAPI Observability Dashboard",
                            }
                        ],
                        "panel_queries": [
                            {
                                "title": "Request Rate",
                                "expr": "sum(rate(http_requests_total[1m]))",
                                "dashboard_uid": "fastapi-observability",
                                "dashboard_title": "FastAPI Observability Dashboard",
                            }
                        ],
                        "live_metrics": [],
                        "alerts": [],
                    }
                }
            raise AssertionError(f"metrics intent must not call {path}")

        with mock.patch.object(hook, "api_request", side_effect=api):
            ctx = self.run_event(
                "UserPromptSubmit",
                prompt=(
                    "Which dashboard is provisioned in Grafana, what is its title "
                    "and UID, and what panels are included in it?"
                ),
            )
        self.assertIsNotNone(ctx)
        self.assertIn("LIVE METRICS", ctx)
        self.assertIn("uid=fastapi-observability", ctx)
        self.assertIn("Request Rate", ctx)
        self.assertIn("grafana/*.json", ctx)

    def test_datasource_health_injects_without_shell(self) -> None:
        def api(_base, path, **kw):
            if path.endswith("/intent"):
                return self._intent(metrics=True)
            if path.endswith("/work/metrics"):
                return {
                    "metrics": {
                        "status": "datasource_health",
                        "provider": "grafana",
                        "datasource_health": [
                            {
                                "uid": "Prometheus",
                                "http_status": 500,
                                "status": "error",
                                "message": "Unable to load datasource metadata",
                                "endpoint": "/api/datasources/uid/Prometheus/health",
                                "ok": False,
                            },
                            {
                                "uid": "PBFA97CFB590B2093",
                                "http_status": 200,
                                "status": "OK",
                                "message": "Successfully queried the Prometheus API.",
                                "endpoint": "/api/datasources/uid/PBFA97CFB590B2093/health",
                                "ok": True,
                            },
                        ],
                        "datasources": [
                            {
                                "name": "Prometheus",
                                "uid": "PBFA97CFB590B2093",
                                "type": "prometheus",
                            }
                        ],
                        "live_metrics": [],
                        "alerts": [],
                    }
                }
            raise AssertionError(f"metrics intent must not call {path}")

        with mock.patch.object(hook, "api_request", side_effect=api):
            ctx = self.run_event(
                "UserPromptSubmit",
                prompt=(
                    "Can you verify the health status of the Prometheus datasource "
                    "in Grafana by querying /api/datasources/uid/Prometheus/health?"
                ),
            )
        self.assertIn("LIVE METRICS", ctx)
        self.assertIn("health Prometheus", ctx)
        self.assertIn("PBFA97CFB590B2093", ctx)
        self.assertIn(".env", ctx)

    def test_dedicated_metrics_fetch_when_context_omits_pack(self) -> None:
        def api(_base, path, **kw):
            if path.endswith("/intent"):
                return self._intent(metrics=True)
            if path.endswith("/work/metrics"):
                return {
                    "metrics": {
                        "status": "dashboard_digest",
                        "dashboards": [{"uid": "x", "title": "Obs"}],
                        "panel_queries": [{"title": "p95", "expr": "histogram_quantile(0.95, x)"}],
                        "live_metrics": [],
                        "alerts": [],
                    }
                }
            raise AssertionError(f"metrics intent must not call {path}")

        with mock.patch.object(hook, "api_request", side_effect=api) as mocked:
            ctx = self.run_event(
                "UserPromptSubmit",
                prompt="Which Grafana dashboard is provisioned and what is its UID?",
            )
        self.assertIn("LIVE METRICS", ctx)
        self.assertIn("uid=x", ctx)
        metric_calls = [c for c in mocked.call_args_list if c.args[1].endswith("/work/metrics")]
        self.assertEqual(len(metric_calls), 1)

    def test_logs_only_still_injects_when_symbols_empty(self) -> None:
        def api(_base, path, **kw):
            if path.endswith("/intent"):
                return self._intent(logs=True)
            if path.endswith("/work/logs"):
                return {
                    "log_events": [
                        {
                            "provider": "elasticsearch",
                            "source": "memory",
                            "level": "error",
                            "service": "api",
                            "title": "timeout",
                            "message": "payment timed out",
                        }
                    ]
                }
            raise AssertionError(f"logs intent must not call {path}")

        with mock.patch.object(hook, "api_request", side_effect=api):
            ctx = self.run_event("UserPromptSubmit", prompt="why did the payment timeout just now")
        self.assertIn("RUNTIME EVIDENCE", ctx)
        self.assertIn("payment timed out", ctx)
        self.assertIn("answer from those cards first", ctx)

    def test_dedicated_logs_fetch_when_context_has_no_cards(self) -> None:
        def api(_base, path, **kw):
            if path.endswith("/intent"):
                return self._intent(logs=True)
            if path.endswith("/work/logs"):
                return {
                    "log_events": [
                        {
                            "provider": "splunk",
                            "source": "live",
                            "level": "ERROR",
                            "service": "task-api",
                            "title": "KeyError",
                            "message": "KeyError: 'change_log'",
                            "top_file": "main.py",
                        }
                    ]
                }
            raise AssertionError(f"logs intent must not call {path}")

        with mock.patch.object(hook, "api_request", side_effect=api) as mocked:
            ctx = self.run_event(
                "UserPromptSubmit",
                prompt="I am not able to update a task with id 1. Can you tell why?",
            )
        self.assertIn("RUNTIME EVIDENCE", ctx)
        self.assertIn("KeyError: 'change_log'", ctx)
        self.assertIn("local server", ctx)
        log_calls = [c for c in mocked.call_args_list if c.args[1].endswith("/work/logs")]
        self.assertEqual(len(log_calls), 1)
        self.assertEqual(log_calls[0].kwargs.get("timeout"), hook.PROMPT_LOGS_TIMEOUT_SECONDS)

    def test_runtime_ask_empty_logs_skips_code_context_tour(self) -> None:
        """Empty dedicated logs must not burn tokens on a /context code tour."""
        def api(_base, path, **kw):
            if path.endswith("/intent"):
                return self._intent(logs=True)
            if path.endswith("/work/logs"):
                return {"log_events": []}
            raise AssertionError(f"logs intent must not call {path}")

        with mock.patch.object(hook, "api_request", side_effect=api):
            ctx = self.run_event("UserPromptSubmit", prompt="why did update task fail in prod")
        self.assertIsNotNone(ctx)
        self.assertIn("mcp__prism__logs", ctx)
        self.assertIn("no cards", ctx)
        self.assertNotIn("Relevant code", ctx)
        self.assertNotIn("main.py", ctx)

    def test_hollow_log_cards_yield_miss_note_not_context(self) -> None:
        """Placeholder stale_cache cards must not count as RUNTIME EVIDENCE."""
        def api(_base, path, **kw):
            if path.endswith("/intent"):
                return self._intent(logs=True)
            if path.endswith("/work/logs"):
                return {
                    "log_events": [
                        {
                            "provider": "elasticsearch",
                            "source": "stale_cache",
                            "level": "ERROR",
                            "service": "unknown",
                            "title": "log event",
                            "message": "log event",
                        }
                    ]
                }
            raise AssertionError(f"hollow logs must not call {path}")

        with mock.patch.object(hook, "api_request", side_effect=api):
            ctx = self.run_event(
                "UserPromptSubmit",
                prompt="Task was not deleted when I called DELETE on /api/tasks/1",
            )
        self.assertIsNotNone(ctx)
        self.assertIn("mcp__prism__logs", ctx)
        self.assertIn("no cards", ctx)
        self.assertNotIn("Relevant code", ctx)
        # Miss note (not a card dump) — diag blurb may still mention RUNTIME EVIDENCE.
        self.assertNotIn("[elasticsearch/stale_cache]", ctx)
        self.assertNotIn("— log event", ctx)

    def test_intent_timeout_runtime_ask_uses_logs_not_context(self) -> None:
        """When /intent fails, runtime-looking prompts still hit /work/logs first."""
        def api(_base, path, **kw):
            if path.endswith("/intent"):
                raise TimeoutError("intent down")
            if path.endswith("/work/logs"):
                return {
                    "log_events": [
                        {
                            "provider": "splunk",
                            "source": "live",
                            "level": "ERROR",
                            "service": "task-api",
                            "title": "DELETE /api/tasks/1 ValueError",
                            "message": "DELETE /api/tasks/1 -> 500 ValueError",
                            "route": "/api/tasks/1",
                            "status_code": "500",
                            "http_method": "DELETE",
                            "exception_type": "ValueError",
                        }
                    ]
                }
            raise AssertionError(f"runtime fail-closed must not call {path}")

        with mock.patch.object(hook, "api_request", side_effect=api):
            ctx = self.run_event(
                "UserPromptSubmit",
                prompt="Task was not deleted when I called DELETE on /api/tasks/{task_id}",
            )
        self.assertIsNotNone(ctx)
        self.assertIn("RUNTIME EVIDENCE", ctx)
        self.assertIn("ValueError", ctx)
        self.assertNotIn("Relevant code", ctx)

    def test_slow_retrieval_injects_nothing(self) -> None:
        with mock.patch.object(hook, "api_request", side_effect=TimeoutError()):
            self.assertIsNone(self.run_event("UserPromptSubmit", prompt="why does checkout double charge sometimes"))

    def test_ticket_in_prompt_is_fetched_once_per_session(self) -> None:
        def api(_base, path, **kw):
            if path.endswith("/work/ticket"):
                return {"text": "# OPS-3: Rotate keys"}
            if path.endswith("/intent"):
                return self._intent(code=True)
            if path.endswith("/context"):
                return {"confidence": 0.0}
            return {}

        with mock.patch.object(hook, "api_request", side_effect=api) as mocked:
            first = self.run_event("UserPromptSubmit", prompt="OPS-3")
            second = self.run_event("UserPromptSubmit", prompt="OPS-3")
        self.assertIn("Rotate keys", first)
        self.assertIsNone(second)
        ticket_calls = [c for c in mocked.call_args_list if c.args[1].endswith("/work/ticket")]
        self.assertEqual(len(ticket_calls), 1)


class CompactionTests(_HookTestCase):
    def write_transcript(self, entries: list[dict]) -> Path:
        path = self.tmp / "t.jsonl"
        path.write_text("\n".join(json.dumps(e) for e in entries) + "\n", encoding="utf-8")
        return path

    def test_snapshot_survives_compaction(self) -> None:
        transcript = self.write_transcript([
            {"type": "user", "message": {"content": "add retries to the charge path"}},
            {"type": "user", "isMeta": True, "message": {"content": "injected reminder"}},
            {"type": "user", "message": {"content": "<command-name>/model</command-name>"}},
            {"type": "assistant", "message": {"content": [
                {"type": "tool_use", "name": "Edit", "input": {"file_path": str(self.repo / "billing.py")}},
                {"type": "tool_use", "name": "Read", "input": {"file_path": str(self.repo / "cart.py")}},
            ]}},
            {"type": "user", "message": {"content": [{"type": "tool_result", "content": "ok"}]}},
            {"type": "user", "message": {"content": [{"type": "text", "text": "also cap it at 3"}]}},
        ])
        state = hook.load_state("s1")
        state["tickets"] = ["PAY-12"]
        hook.save_state("s1", state)

        with mock.patch.object(hook, "api_request") as api:
            self.run_event("PreCompact", transcript_path=str(transcript))
        snapshot = hook.load_state("s1")["compact_snapshot"]
        self.assertIn("Tickets: PAY-12", snapshot)
        self.assertIn("- billing.py", snapshot)
        self.assertNotIn("cart.py", snapshot)  # read, not changed
        self.assertIn("add retries", snapshot)
        self.assertIn("also cap it at 3", snapshot)
        self.assertNotIn("injected reminder", snapshot)
        self.assertNotIn("command-name", snapshot)
        self.assertEqual(api.call_args.args[1], "/api/v1/extension/remember")

        self.set_branch("main")
        with mock.patch.object(hook, "api_request"):
            ctx = self.run_event("SessionStart", source="compact")
        self.assertIn("also cap it at 3", ctx)

    def test_clear_does_not_reinject_snapshot(self) -> None:
        hook.save_state("s1", {"compact_snapshot": "## Session state saved before compaction"})
        self.set_branch("main")
        self.assertIsNone(self.run_event("SessionStart", source="clear"))


class StopDedupTests(_HookTestCase):
    def test_lines_of_one_message_count_once(self) -> None:
        usage = {"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 100}
        lines = [
            {"type": "assistant", "message": {"id": "msg_1", "model": "m", "usage": usage, "content": [{"type": "text"}]}},
            {"type": "assistant", "message": {"id": "msg_1", "model": "m", "usage": usage, "content": [{"type": "tool_use"}]}},
            {"type": "assistant", "message": {"id": "msg_2", "model": "m", "usage": usage}},
        ]
        transcript = self.tmp / "t.jsonl"
        transcript.write_text("\n".join(json.dumps(e) for e in lines) + "\n")
        with mock.patch.object(hook, "api_request") as api:
            hook.handle_stop({"session_id": "s1", "transcript_path": str(transcript), "cwd": str(self.repo)}, CONFIG)
        body = api.call_args.kwargs["body"]
        self.assertEqual(body["message_count"], 2)
        self.assertEqual(body["cache_read_tokens"], 200)

        # A message's remaining lines landing after the previous Stop still count once.
        with open(transcript, "a") as fh:
            fh.write(json.dumps(lines[2]) + "\n")
        with mock.patch.object(hook, "api_request") as api:
            hook.handle_stop({"session_id": "s1", "transcript_path": str(transcript), "cwd": str(self.repo)}, CONFIG)
        api.assert_not_called()


if __name__ == "__main__":
    unittest.main()
