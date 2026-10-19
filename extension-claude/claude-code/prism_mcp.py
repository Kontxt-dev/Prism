#!/usr/bin/env python3
"""Prism MCP server for Claude Code (stdio, stdlib only).

Registered by Prism Agent as the user-scope MCP server "prism". Gives the
model symbol-level tools backed by Prism's index so it can find and read one
definition instead of grepping and reading whole files:

    outline(file_path)             symbols in a file, no bodies
    symbol(name, file_path?)       a definition's current body, read from disk
    references(name, file_path?)   callers, callees and covering tests
    ticket(key)                    a Jira/Notion ticket with requirements
    logs(query)                    live ES/Splunk errors (digest cache fallback)
    metrics(query)                 live Grafana/Prometheus series + alert webhooks
    search(query)                  semantic search when the name is unknown
    remember(text)                 save a durable fact to Prism memory

The index says *where*; bodies are read from the working tree so the model
never edits against a stale snapshot. If the file moved on since indexing,
the symbol is relocated by name and the output says so.

Outside an indexed project (or before pairing) tools/list is empty, so the
server costs nothing in unrelated repos. Config, HTTP and the indexed-project
gate are shared with prism_context_hook.py, which lives next to this file.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import prism_context_hook as hook  # noqa: E402

SERVER_INFO = {"name": "prism", "version": "1.0.0"}
DEFAULT_PROTOCOL_VERSION = "2025-06-18"
MAX_BODY_LINES = 150
MAX_BODIES = 3
# A line that *defines* a name (not one that calls it): a declaration keyword
# somewhere before the name. Used only when the indexed line range no longer
# holds the symbol; the nearest such line to the indexed position wins.
DEFINITION_RE_TEMPLATE = (
    r"\b(?:def|class|func|function|fn|const|let|var|type|interface|struct|enum|trait|impl|module"
    r"|public|private|protected|static|void|override)\b.*\b{name}\b"
)

TOOLS = [
    {
        "name": "outline",
        "description": (
            "List the symbols (functions, classes, methods, types) defined in one file with their line ranges and "
            "signatures, without bodies. Use before reading a large file to find the part you need."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["file_path"],
            "properties": {"file_path": {"type": "string", "description": "Path relative to the repo root, or absolute."}},
        },
    },
    {
        "name": "symbol",
        "description": (
            "Return the current source of a function/class/method by name, read from disk, with line numbers. "
            "Accepts a bare name or a qualified name (Class.method). Pass file_path to disambiguate."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["name"],
            "properties": {
                "name": {"type": "string"},
                "file_path": {"type": "string"},
                "include_body": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "references",
        "description": (
            "Callers, callees and covering tests of a symbol, from Prism's call graph. Use before changing a "
            "function's behaviour or signature to see what depends on it. Dynamic calls (reflection, string "
            "dispatch) are not in the graph -- confirm with Grep when the result looks incomplete."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["name"],
            "properties": {"name": {"type": "string"}, "file_path": {"type": "string"}},
        },
    },
    {
        "name": "ticket",
        "description": (
            "Load a Jira issue (e.g. PAY-123) or Notion page synced into Prism: description, requirements, "
            "constraints, out-of-scope items and the code Prism links to it."
        ),
        "inputSchema": {"type": "object", "required": ["key"], "properties": {"key": {"type": "string"}}},
    },
    {
        "name": "logs",
        "description": (
            "Fetch recent application errors/warnings from Elasticsearch or Splunk bound to this Prism project. "
            "Use for failures, exceptions, 5xx, timeouts, or 'why does X fail' questions. Prefers live search; "
            "falls back to Prism signature digests if the connector is unreachable."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["query"],
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Natural-language failure question or error terms (e.g. 'delete task failed').",
                }
            },
        },
    },
    {
        "name": "metrics",
        "description": (
            "Query live Grafana/Prometheus metrics (and recent Grafana alert webhooks) for this Prism project. "
            "Use for latency, which route/handler is slowest, error rate, 5xx counts, SLOs, provisioned "
            "dashboards (title/UID/panels), datasource health (/api/datasources/uid/.../health), or "
            "'how many X' metric questions. Returns synced dashboard digests, panel PromQL, and "
            "datasource health — prefer this over Bash/curl of Grafana/Prometheus or reading .env tokens. "
            "Keep route/handler words in the query for live series."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["query"],
            "properties": {
                "query": {
                    "type": "string",
                    "description": (
                        "Natural-language metrics question (e.g. 'which handler has highest p95 latency')."
                    ),
                },
                "promql": {
                    "type": "string",
                    "description": "Optional exact PromQL to run first (e.g. from a known panel).",
                },
            },
        },
    },
    {
        "name": "search",
        "description": (
            "Semantic search over the indexed code, tickets, application logs, metrics hints and memory for a "
            "natural-language question. Use when you don't know the symbol name; prefer symbol/references when "
            "you do, logs for runtime log failures, and metrics for Grafana/Prometheus questions."
        ),
        "inputSchema": {"type": "object", "required": ["query"], "properties": {"query": {"type": "string"}}},
    },
    {
        "name": "remember",
        "description": "Save a durable fact about this project (a decision, a gotcha) to Prism memory for future sessions.",
        "inputSchema": {
            "type": "object",
            "required": ["text"],
            "properties": {"text": {"type": "string"}, "file_path": {"type": "string"}},
        },
    },
]


class ToolError(Exception):
    pass


class Server:
    def __init__(self, root: Path, config: dict | None) -> None:
        self.root = root
        self.project = root.name
        self.config = config
        self._enabled: bool | None = None

    def _refresh_config(self) -> dict | None:
        """Re-read token/api_base each call — MCP process outlives re-pair/Enable."""
        fresh = hook.load_config()
        if fresh:
            prev = (self.config or {}).get("device_token")
            self.config = fresh
            if fresh.get("device_token") != prev:
                self._enabled = None  # re-check index with new auth
            return self.config
        # File/env missing after re-pair wipe — do not keep a stale token.
        self.config = None
        self._enabled = False
        return None

    @property
    def enabled(self) -> bool:
        self._refresh_config()
        if self._enabled is None:
            self._enabled = bool(self.config) and hook.is_project_indexed(self.project, self.config)
        return self._enabled

    # --- backend ---------------------------------------------------------

    def _post(self, path: str, body: dict, timeout: float = 20) -> dict:
        cfg = self._refresh_config()
        if not cfg or not cfg.get("device_token"):
            raise ToolError("Prism device token missing; re-pair Claude Code in Prism Agent")
        try:
            return hook.api_request(
                cfg["api_base"],
                f"/api/v1/extension{path}",
                method="POST",
                body={"project_name": self.project, **body},
                token=cfg["device_token"],
                timeout=timeout,
            )
        except hook.urllib.error.HTTPError as exc:
            if exc.code == 404:
                raise ToolError("not found in Prism") from exc
            if exc.code == 401:
                raise ToolError(
                    "Prism returned HTTP 401 (device token rejected). "
                    "Re-Enable Claude Code in Prism Agent, then start a new session."
                ) from exc
            raise ToolError(f"Prism returned HTTP {exc.code}") from exc
        except hook.REQUEST_ERRORS as exc:
            raise ToolError(f"Prism unreachable ({exc}); use Grep/Read instead") from exc

    # --- local files -------------------------------------------------------

    def rel(self, file_path: str) -> str:
        p = Path(file_path)
        if p.is_absolute():
            try:
                return p.resolve().relative_to(self.root).as_posix()
            except ValueError:
                return file_path
        return p.as_posix().removeprefix("./")

    def read_lines(self, rel_path: str) -> list[str] | None:
        try:
            return (self.root / rel_path).read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return None

    def locate(self, lines: list[str], name: str, start: int, end: int) -> tuple[int, int, str | None]:
        """Returns (start, end, note). The indexed range is trusted when the
        name appears near its start; otherwise the nearest definition-looking
        line is used and the range keeps its original length."""
        short = re.split(r"[.:#/]", name)[-1] or name
        window = lines[max(start - 1, 0): start + 3]
        if any(short in line for line in window):
            return start, min(end, len(lines)), None
        pattern = re.compile(DEFINITION_RE_TEMPLATE.format(name=re.escape(short)))
        hits = [i + 1 for i, line in enumerate(lines) if pattern.search(line)]
        if not hits:
            return 0, 0, f"`{short}` not found in the current file (index may be stale); Grep for it"
        new_start = min(hits, key=lambda n: abs(n - start))
        length = max(end - start, 0)
        note = f"moved since indexing (indexed at L{start}, now L{new_start}); end line estimated"
        return new_start, min(new_start + length, len(lines)), note

    # --- tools -------------------------------------------------------------

    def outline(self, file_path: str) -> str:
        rel_path = self.rel(file_path)
        symbols = self._post("/code/outline", {"file_path": rel_path}).get("symbols") or []
        if not symbols:
            return f"No indexed symbols in {rel_path} (unindexed file or unsupported language). Read it directly."
        lines = self.read_lines(rel_path)
        size = f"{len(lines)} lines, " if lines is not None else ""
        out = [f"{rel_path} ({size}{len(symbols)} symbols). Read only the L-range you need, not the whole file."]
        for s in symbols:
            sig = (s.get("signature") or s.get("name") or "").strip().splitlines()[0][:160]
            doc = f"  # {s['doc']}" if s.get("doc") else ""
            out.append(f"L{s.get('start_line')}-{s.get('end_line')} {s.get('kind')} {sig}{doc}")
        return "\n".join(out)

    def symbol(self, name: str, file_path: str | None = None, include_body: bool = True) -> str:
        body = {"name": name, "limit": 5}
        if file_path:
            body["file_path"] = self.rel(file_path)
        matches = self._post("/code/symbols", body).get("symbols") or []
        if not matches:
            return f"No indexed symbol named `{name}`. Try search(query) or Grep."
        out: list[str] = []
        for i, s in enumerate(matches):
            path, start, end = s.get("file_path") or "", int(s.get("start_line") or 0), int(s.get("end_line") or 0)
            header = f"{s.get('kind')} {s.get('qualified_name')} — {path}:{start}-{end}"
            if not include_body or i >= MAX_BODIES:
                out.append(header)
                continue
            lines = self.read_lines(path)
            if lines is None:
                out.append(f"{header}\n(file not on disk here)")
                continue
            start, end, note = self.locate(lines, s.get("qualified_name") or name, start, end)
            if not start:
                out.append(f"{header}\n({note})")
                continue
            shown_end = min(end, start + MAX_BODY_LINES - 1)
            header = f"{s.get('kind')} {s.get('qualified_name')} — {path}:{start}-{end}"
            numbered = "\n".join(f"{n:>5}\t{lines[n - 1]}" for n in range(start, shown_end + 1))
            parts = [header]
            if note:
                parts.append(f"({note})")
            parts.append(numbered)
            if shown_end < end:
                parts.append(f"… {end - shown_end} more lines: Read offset={shown_end + 1} limit={end - shown_end}")
            parts.append(f"To edit: Read {path} offset={start} limit={end - start + 1} first (Edit requires a Read).")
            out.append("\n".join(parts))
        if len(matches) > 1:
            out.insert(0, f"{len(matches)} matches for `{name}`:")
        return "\n\n".join(out)

    def references(self, name: str, file_path: str | None = None) -> str:
        body = {"name": name}
        if file_path:
            body["file_path"] = self.rel(file_path)
        res = self._post("/code/references", body)
        sym = res.get("symbol")
        if not sym:
            return f"No indexed symbol named `{name}`. Grep for callers instead."

        def fmt(rows: list[dict]) -> list[str]:
            return [f"- {r.get('qualified_name')} — {r.get('file_path')}:{r.get('start_line')}" for r in rows]

        out = [f"{sym.get('qualified_name')} — {sym.get('file_path')}:{sym.get('start_line')}-{sym.get('end_line')}"]
        for title, key in (("Callers", "callers"), ("Callees", "callees"), ("Tests", "tests")):
            rows = res.get(key) or []
            out.append(f"{title} ({len(rows)}):" if rows else f"{title}: none in the graph")
            out += fmt(rows)
            if key == "callers" and not rows:
                # The graph only has direct calls; a function passed as a value
                # (callback, handler registration) shows no callers at all.
                out += self.text_references(sym.get("name") or name, sym.get("file_path"), sym.get("start_line"))
        if res.get("ambiguous"):
            out.append("Other symbols with this name (pass file_path to pick one):")
            out += [f"- {a.get('qualified_name')} — {a.get('file_path')}:{a.get('start_line')}" for a in res["ambiguous"]]
        return "\n".join(out)

    def text_references(self, name: str, def_path: str | None, def_line: int | None, limit: int = 15) -> list[str]:
        bare = name.rsplit(".", 1)[-1]
        try:
            proc = subprocess.run(
                ["git", "grep", "-n", "-w", "-I", "--", bare],
                cwd=self.root, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5,
            )
        except (OSError, subprocess.TimeoutExpired):
            return []
        hits = []
        for line in proc.stdout.splitlines():
            path, _, rest = line.partition(":")
            lineno, _, text = rest.partition(":")
            if path == def_path and lineno == str(def_line):
                continue
            hits.append(f"- {path}:{lineno} {text.strip()[:120]}")
        if not hits:
            return []
        more = f" (first {limit} of {len(hits)})" if len(hits) > limit else ""
        return [f"Text matches for `{bare}`, not in the call graph{more}:"] + hits[:limit]

    def ticket(self, key: str) -> str:
        return self._post("/work/ticket", {"work_key": key.strip()}, timeout=30).get("text") or f"{key}: empty ticket"

    def logs(self, query: str) -> str:
        res = self._post("/work/logs", {"query": query[:1000], "limit": 12}, timeout=30)
        text = (res.get("text") or "").strip()
        if text:
            return text
        return "No application log evidence found."

    def metrics(self, query: str, promql: str | None = None) -> str:
        body: dict = {"query": query[:1000], "limit": 8}
        if promql and str(promql).strip():
            body["promql"] = str(promql).strip()[:4000]
        res = self._post("/work/metrics", body, timeout=45)
        text = (res.get("text") or "").strip()
        if text:
            return text
        return "No live metrics or Grafana alerts found."

    def search(self, query: str) -> str:
        res = self._post("/context", {"query": query[:1000], "limit": 8}, timeout=45)
        symbols = res.get("symbols") or []
        out = [f"confidence {float(res.get('confidence') or 0):.2f}; paths relative to {self.root}"]
        for s in symbols[:8]:
            code = (s.get("code") or "").strip().splitlines()
            first = f" — {code[0][:120]}" if code else ""
            out.append(f"- {s.get('file_path')}:{s.get('lines')} {s.get('qualified_name') or ''}{first}")
        for w in (res.get("work_items") or [])[:3]:
            out.append(f"- ticket [{w.get('key') or w.get('id')}] {w.get('title') or ''} ({w.get('status') or ''})")
        for ev in (res.get("log_events") or [])[:3]:
            src = ev.get("source") or "live"
            provider = ev.get("provider") or "logs"
            level = ev.get("level") or "?"
            title = (ev.get("title") or "event").replace("\n", " ")[:120]
            top = ev.get("top_file")
            top_bit = f" @ {top}" if top else ""
            out.append(f"- log [{provider}/{src}] {level}{top_bit} — {title}")
        pack = res.get("pack") if isinstance(res.get("pack"), dict) else {}
        metrics = pack.get("metrics") if isinstance(pack, dict) else None
        if isinstance(metrics, dict):
            for d in (metrics.get("dashboards") or [])[:4]:
                if not isinstance(d, dict):
                    continue
                title = d.get("title") or "dashboard"
                uid = d.get("uid")
                out.append(f"- dashboard {title}" + (f" uid={uid}" if uid else ""))
            for p in (metrics.get("panel_queries") or [])[:4]:
                if isinstance(p, dict):
                    out.append(
                        f"- panel [{p.get('dashboard_title') or p.get('dashboard_uid') or '?'}] "
                        f"{p.get('title') or 'panel'}"
                    )
            live = metrics.get("live_metrics") or []
            for item in live[:3]:
                if not isinstance(item, dict):
                    continue
                label = item.get("label") or "metric"
                last = item.get("last")
                err = item.get("error")
                if err:
                    out.append(f"- metric [{label}] error={err}")
                else:
                    out.append(f"- metric [{label}] last={last}")
            for alert in (metrics.get("alerts") or [])[:2]:
                if isinstance(alert, dict):
                    out.append(
                        f"- alert [{alert.get('status') or alert.get('state') or '?'}] "
                        f"{alert.get('title') or 'alert'}"
                    )
            if metrics.get("live_error") and metrics.get("status") not in {"dashboard_digest"}:
                out.append(f"- metrics note: {metrics.get('live_error')}")
        return "\n".join(out) if len(out) > 1 else "No confident matches. Use Grep."

    def remember(self, text: str, file_path: str | None = None) -> str:
        body = {"text": text[:2000]}
        if file_path:
            body["file_path"] = self.rel(file_path)
        self._post("/remember", body, timeout=15)
        return "Saved to Prism memory."

    def call(self, name: str, args: dict) -> str:
        handlers = {
            "outline": lambda: self.outline(str(args["file_path"])),
            "symbol": lambda: self.symbol(str(args["name"]), args.get("file_path"), bool(args.get("include_body", True))),
            "references": lambda: self.references(str(args["name"]), args.get("file_path")),
            "ticket": lambda: self.ticket(str(args["key"])),
            "logs": lambda: self.logs(str(args["query"])),
            "metrics": lambda: self.metrics(str(args["query"]), args.get("promql")),
            "search": lambda: self.search(str(args["query"])),
            "remember": lambda: self.remember(str(args["text"]), args.get("file_path")),
        }
        if not self.enabled:
            raise ToolError(f"Prism has not indexed {self.project}; use Grep/Read")
        if name not in handlers:
            raise ToolError(f"unknown tool: {name}")
        try:
            return handlers[name]()
        except KeyError as exc:
            raise ToolError(f"missing argument: {exc.args[0]}") from exc

    # --- JSON-RPC ------------------------------------------------------------

    def handle(self, msg: dict) -> dict | None:
        method, msg_id = msg.get("method"), msg.get("id")
        if msg_id is None:
            return None  # notification (initialized, cancelled, ...)
        params = msg.get("params") or {}
        if method == "initialize":
            result = {
                "protocolVersion": params.get("protocolVersion") or DEFAULT_PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": SERVER_INFO,
            }
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": TOOLS if self.enabled else []}
        elif method == "tools/call":
            try:
                text, is_error = self.call(params.get("name", ""), params.get("arguments") or {}), False
            except ToolError as exc:
                text, is_error = str(exc), True
            result = {"content": [{"type": "text", "text": text}], "isError": is_error}
        else:
            return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32601, "message": f"method not found: {method}"}}
        return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def main() -> int:
    root = Path(os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()).resolve()
    server = Server(root, hook.load_config())
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            response = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}
        else:
            response = server.handle(msg) if isinstance(msg, dict) else None
        if response is not None:
            sys.stdout.write(json.dumps(response) + "\n")
            sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
