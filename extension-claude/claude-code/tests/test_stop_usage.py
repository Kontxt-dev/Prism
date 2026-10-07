"""Unit tests for prism_context_hook.py's Stop-event usage reporting.

No existing Python test harness covers this script (it's only exercised
indirectly by the Go-side settings-wiring tests), so this is a new,
dependency-free unittest module. Run with:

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


def _write_transcript(path: Path, entries: list[dict]) -> None:
    path.write_text("\n".join(json.dumps(e) for e in entries) + "\n", encoding="utf-8")


class HandleStopTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp_path = Path(self._tmp.name)
        hook.STATE_DIR = self.tmp_path / "hook-state"
        hook.KNOWN_PROJECTS_CACHE_PATH = self.tmp_path / "hook-state" / "_known_projects.json"
        self.config = {"api_base": "http://localhost:8000", "device_token": "tok"}
        # These tests are about the transcript-diffing logic, not the
        # indexed-project gate -- that gate has its own test class below.
        self._indexed_patch = mock.patch.object(hook, "is_project_indexed", return_value=True)
        self._indexed_patch.start()
        self.addCleanup(self._indexed_patch.stop)

    def _payload(self, transcript: Path, session_id: str = "sess-1") -> dict:
        return {
            "session_id": session_id,
            "transcript_path": str(transcript),
            "cwd": str(self.tmp_path),
        }

    def test_sums_new_assistant_turns_and_posts_once(self) -> None:
        transcript = self.tmp_path / "transcript.jsonl"
        _write_transcript(
            transcript,
            [
                {"type": "user", "message": {"role": "user", "content": "hi"}},
                {
                    "type": "assistant",
                    "message": {
                        "model": "claude-sonnet-5",
                        "usage": {
                            "input_tokens": 100,
                            "output_tokens": 50,
                            "cache_creation_input_tokens": 10,
                            "cache_read_input_tokens": 5,
                        },
                    },
                },
            ],
        )
        with mock.patch.object(hook, "api_request") as mock_post:
            result = hook.handle_stop(self._payload(transcript), self.config)

        self.assertEqual(result, 0)
        mock_post.assert_called_once()
        _, kwargs = mock_post.call_args
        body = kwargs["body"]
        self.assertEqual(body["model"], "claude-sonnet-5")
        self.assertEqual(body["input_tokens"], 100)
        self.assertEqual(body["output_tokens"], 50)
        self.assertEqual(body["cache_creation_tokens"], 10)
        self.assertEqual(body["cache_read_tokens"], 5)
        self.assertEqual(body["message_count"], 1)
        self.assertNotIn("prompt", body)
        self.assertNotIn("message", body)

    def test_second_call_only_sums_new_lines(self) -> None:
        transcript = self.tmp_path / "transcript.jsonl"
        _write_transcript(
            transcript,
            [
                {
                    "type": "assistant",
                    "message": {"model": "m1", "usage": {"input_tokens": 100, "output_tokens": 50}},
                }
            ],
        )
        with mock.patch.object(hook, "api_request"):
            hook.handle_stop(self._payload(transcript), self.config)

        with open(transcript, "a", encoding="utf-8") as fh:
            fh.write(
                json.dumps(
                    {
                        "type": "assistant",
                        "message": {"model": "m1", "usage": {"input_tokens": 20, "output_tokens": 10}},
                    }
                )
                + "\n"
            )

        with mock.patch.object(hook, "api_request") as mock_post:
            hook.handle_stop(self._payload(transcript), self.config)

        mock_post.assert_called_once()
        body = mock_post.call_args.kwargs["body"]
        self.assertEqual(body["input_tokens"], 20)
        self.assertEqual(body["output_tokens"], 10)

    def test_no_new_lines_skips_the_post(self) -> None:
        transcript = self.tmp_path / "transcript.jsonl"
        _write_transcript(
            transcript,
            [{"type": "assistant", "message": {"model": "m1", "usage": {"input_tokens": 1, "output_tokens": 1}}}],
        )
        with mock.patch.object(hook, "api_request"):
            hook.handle_stop(self._payload(transcript), self.config)

        with mock.patch.object(hook, "api_request") as mock_post:
            result = hook.handle_stop(self._payload(transcript), self.config)

        self.assertEqual(result, 0)
        mock_post.assert_not_called()

    def test_rotated_transcript_resets_offset(self) -> None:
        transcript = self.tmp_path / "transcript.jsonl"
        _write_transcript(
            transcript,
            [
                {"type": "assistant", "message": {"model": "m1", "usage": {"input_tokens": 1, "output_tokens": 1}}},
                {"type": "assistant", "message": {"model": "m1", "usage": {"input_tokens": 1, "output_tokens": 1}}},
                {"type": "assistant", "message": {"model": "m1", "usage": {"input_tokens": 1, "output_tokens": 1}}},
            ],
        )
        with mock.patch.object(hook, "api_request"):
            hook.handle_stop(self._payload(transcript), self.config)

        # Simulate a cleared/rotated transcript that's now shorter than the
        # previously recorded offset.
        _write_transcript(
            transcript,
            [{"type": "assistant", "message": {"model": "m2", "usage": {"input_tokens": 7, "output_tokens": 3}}}],
        )
        with mock.patch.object(hook, "api_request") as mock_post:
            hook.handle_stop(self._payload(transcript), self.config)

        mock_post.assert_called_once()
        body = mock_post.call_args.kwargs["body"]
        self.assertEqual(body["input_tokens"], 7)
        self.assertEqual(body["model"], "m2")

    def test_missing_transcript_path_is_a_noop(self) -> None:
        with mock.patch.object(hook, "api_request") as mock_post:
            result = hook.handle_stop({"session_id": "s"}, self.config)
        self.assertEqual(result, 0)
        mock_post.assert_not_called()

    def test_network_failure_is_swallowed(self) -> None:
        import urllib.error

        transcript = self.tmp_path / "transcript.jsonl"
        _write_transcript(
            transcript,
            [{"type": "assistant", "message": {"model": "m1", "usage": {"input_tokens": 1, "output_tokens": 1}}}],
        )
        with mock.patch.object(hook, "api_request", side_effect=urllib.error.URLError("down")):
            result = hook.handle_stop(self._payload(transcript), self.config)
        self.assertEqual(result, 0)

    def test_unindexed_project_never_reports_usage(self) -> None:
        transcript = self.tmp_path / "transcript.jsonl"
        _write_transcript(
            transcript,
            [{"type": "assistant", "message": {"model": "m1", "usage": {"input_tokens": 1, "output_tokens": 1}}}],
        )
        self._indexed_patch.stop()  # use the real gate for this one test
        with mock.patch.object(hook, "_fetch_known_projects", return_value={}):
            with mock.patch.object(hook, "api_request") as mock_post:
                result = hook.handle_stop(self._payload(transcript), self.config)
        self._indexed_patch.start()  # keep addCleanup's stop() balanced
        self.assertEqual(result, 0)
        mock_post.assert_not_called()


class IsProjectIndexedTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp_path = Path(self._tmp.name)
        hook.STATE_DIR = self.tmp_path / "hook-state"
        hook.KNOWN_PROJECTS_CACHE_PATH = self.tmp_path / "hook-state" / "_known_projects.json"
        self.config = {"api_base": "http://localhost:8000", "device_token": "tok"}

    def test_ready_project_is_indexed(self) -> None:
        with mock.patch.object(
            hook, "_fetch_known_projects", return_value={"owncast": "ready_semantic"}
        ):
            self.assertTrue(hook.is_project_indexed("owncast", self.config))

    def test_unknown_project_is_not_indexed(self) -> None:
        with mock.patch.object(
            hook, "_fetch_known_projects", return_value={"owncast": "ready_semantic"}
        ):
            self.assertFalse(hook.is_project_indexed("some-other-repo", self.config))

    def test_pending_project_is_not_indexed(self) -> None:
        with mock.patch.object(
            hook, "_fetch_known_projects", return_value={"fresh-repo": "pending"}
        ):
            self.assertFalse(hook.is_project_indexed("fresh-repo", self.config))

    def test_fetch_failure_with_no_prior_cache_fails_closed(self) -> None:
        with mock.patch.object(hook, "_fetch_known_projects", return_value=None):
            self.assertFalse(hook.is_project_indexed("owncast", self.config))

    def test_second_call_within_ttl_uses_cache_not_a_second_fetch(self) -> None:
        with mock.patch.object(
            hook, "_fetch_known_projects", return_value={"owncast": "ready_semantic"}
        ) as mock_fetch:
            hook.is_project_indexed("owncast", self.config)
            hook.is_project_indexed("owncast", self.config)
        mock_fetch.assert_called_once()

    def test_stale_cache_triggers_a_refetch(self) -> None:
        with mock.patch.object(
            hook, "_fetch_known_projects", return_value={"owncast": "ready_semantic"}
        ):
            hook.is_project_indexed("owncast", self.config)

        cache = hook._load_known_projects_cache()
        cache["fetched_at"] -= hook.KNOWN_PROJECTS_TTL_SECONDS + 1
        hook._save_known_projects_cache(cache)

        with mock.patch.object(
            hook, "_fetch_known_projects", return_value={"owncast": "ready_semantic"}
        ) as mock_fetch:
            hook.is_project_indexed("owncast", self.config)
        mock_fetch.assert_called_once()


if __name__ == "__main__":
    unittest.main()
