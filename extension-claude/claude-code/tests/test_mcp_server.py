"""End-to-end tests for prism_mcp.py: the real script over stdio JSON-RPC,
against a fake Prism backend on localhost.

    python -m unittest discover -s extension-claude/claude-code/tests
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "prism_mcp.py"

BILLING = """import time


def helper():
    return 1


def charge(amount):
    if amount <= 0:
        raise ValueError("amount")
    return amount
"""


class FakePrism(BaseHTTPRequestHandler):
    indexed: dict[str, str] = {}
    requests: list[tuple[str, dict]] = []
    no_callers = False

    def log_message(self, *args) -> None:  # keep test output clean
        pass

    def _send(self, status: int, payload) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if self.path == "/api/v1/extension/projects":
            self._send(200, [{"name": n, "index_status": s} for n, s in self.indexed.items()])
        else:
            self._send(404, {})

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakePrism.requests.append((self.path, body))
        # Indexed at line 4, but the file on disk has moved `charge` down to line 8.
        charge = {"name": "charge", "qualified_name": "billing.charge", "kind": "function", "file_path": "billing.py",
                  "start_line": 4, "end_line": 7, "signature": "def charge(amount)"}
        routes = {
            "/api/v1/extension/code/outline": {"symbols": [
                {**charge, "doc": "Charge a card."},
                {"name": "helper", "qualified_name": "billing.helper", "kind": "function", "file_path": "billing.py",
                 "start_line": 4, "end_line": 5, "signature": "def helper()"},
            ]},
            "/api/v1/extension/code/symbols": {"symbols": [charge] if body.get("name") == "charge" else []},
            "/api/v1/extension/code/references": {
                "symbol": charge, "ambiguous": [],
                "callers": [] if FakePrism.no_callers else [{"qualified_name": "cart.checkout", "file_path": "cart.py", "start_line": 3}],
                "callees": [], "tests": [{"qualified_name": "test_charge", "file_path": "tests/test_billing.py", "start_line": 1}],
            },
        }
        if self.path == "/api/v1/extension/work/ticket":
            self._send(404, {"detail": "not found"})
        elif self.path in routes:
            self._send(200, routes[self.path])
        else:
            self._send(404, {})


class McpServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.httpd = HTTPServer(("127.0.0.1", 0), FakePrism)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.httpd.shutdown()

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / "home"
        self.home.mkdir()
        self.repo = Path(tmp.name) / "shop"
        self.repo.mkdir()
        (self.repo / "billing.py").write_text(BILLING)
        FakePrism.indexed = {"shop": "ready_semantic"}
        FakePrism.requests = []
        FakePrism.no_callers = False

    def session(self, *messages: dict) -> list[dict]:
        env = {
            **os.environ,
            "HOME": str(self.home),
            "USERPROFILE": str(self.home),
            "PRISM_API_BASE": f"http://127.0.0.1:{self.httpd.server_port}",
            "PRISM_DEVICE_TOKEN": "tok",
        }
        env.pop("CLAUDE_PROJECT_DIR", None)
        stdin = "".join(json.dumps(m) + "\n" for m in messages)
        proc = subprocess.run(
            [sys.executable, str(SCRIPT)], input=stdin, capture_output=True, text=True,
            cwd=self.repo, env=env, timeout=20,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]

    def call(self, tool: str, **arguments) -> dict:
        responses = self.session({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": arguments}})
        return responses[0]["result"]

    def test_handshake_and_tool_list(self) -> None:
        responses = self.session(
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26", "capabilities": {}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "nope"},
        )
        self.assertEqual([r["id"] for r in responses], [1, 2, 3])  # the notification gets no reply
        self.assertEqual(responses[0]["result"]["protocolVersion"], "2025-03-26")
        names = {t["name"] for t in responses[1]["result"]["tools"]}
        self.assertEqual(names, {"outline", "symbol", "references", "ticket", "logs", "search", "remember"})
        self.assertEqual(responses[2]["error"]["code"], -32601)

    def test_unindexed_project_exposes_no_tools(self) -> None:
        FakePrism.indexed = {"other": "ready_semantic"}
        responses = self.session({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        self.assertEqual(responses[0]["result"]["tools"], [])

    def test_symbol_reads_current_body_and_relocates_stale_ranges(self) -> None:
        result = self.call("symbol", name="charge")
        text = result["content"][0]["text"]
        self.assertFalse(result["isError"])
        self.assertIn("indexed at L4, now L8", text)
        self.assertIn("    8\tdef charge(amount):", text)
        self.assertIn('raise ValueError("amount")', text)
        self.assertNotIn("def helper", text)
        self.assertIn("Read billing.py offset=8", text)

    def test_absolute_paths_are_sent_repo_relative(self) -> None:
        self.call("outline", file_path=str(self.repo / "billing.py"))
        self.assertEqual(FakePrism.requests[-1][1]["file_path"], "billing.py")
        self.assertEqual(FakePrism.requests[-1][1]["project_name"], "shop")

    def test_outline_and_references_format(self) -> None:
        outline = self.call("outline", file_path="billing.py")["content"][0]["text"]
        self.assertIn("L4-7 function def charge(amount)  # Charge a card.", outline)
        refs = self.call("references", name="charge")["content"][0]["text"]
        self.assertIn("Callers (1):\n- cart.checkout — cart.py:3", refs)
        self.assertIn("Callees: none in the graph", refs)
        self.assertIn("- test_charge — tests/test_billing.py:1", refs)

    def test_no_graph_callers_falls_back_to_text_matches(self) -> None:
        # A function registered as a callback has no call edges in the graph.
        FakePrism.no_callers = True
        (self.repo / "server.py").write_text("handlers = {'pay': charge}\n")
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True)
        subprocess.run(["git", "add", "."], cwd=self.repo, check=True)
        refs = self.call("references", name="charge")["content"][0]["text"]
        self.assertIn("Callers: none in the graph", refs)
        self.assertIn("Text matches for `charge`, not in the call graph:", refs)
        self.assertIn("- server.py:1 handlers = {'pay': charge}", refs)

    def test_backend_404_is_a_tool_error_not_a_crash(self) -> None:
        result = self.call("ticket", key="PAY-404")
        self.assertTrue(result["isError"])
        self.assertIn("not found", result["content"][0]["text"])

    def test_unknown_symbol_points_to_fallback(self) -> None:
        text = self.call("symbol", name="missing")["content"][0]["text"]
        self.assertIn("Grep", text)


if __name__ == "__main__":
    unittest.main()
