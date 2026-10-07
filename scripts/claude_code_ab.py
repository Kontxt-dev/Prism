#!/usr/bin/env python3
"""A/B harness: does the Prism Claude Code integration actually save tokens?

Runs the same tasks headless (`claude -p`) with Prism on and off, each run in
a fresh git worktree of the target repo at HEAD, and compares tokens, cost,
turns, time, tool calls and diff size -- plus an optional per-task check
command, because savings on a wrong answer are not savings.

    python3 scripts/claude_code_ab.py --repo ~/code/shop --tasks tasks.json --runs 3
    python3 scripts/claude_code_ab.py ... --model claude-haiku-4-5 --max-budget-usd 1 -- --allowedTools "Bash(pytest:*)"

tasks.json:
    [{"id": "retry", "prompt": "PAY-12: retry failed charges", "check": "pytest tests/test_billing.py -q"}]

Arms:
    prism     everything the Prism Agent installed: hooks, MCP tools, prism-build
    baseline  same machine and settings with PRISM_CLAUDE_CODE_DISABLED=1 (hooks
              and MCP go inert) and prism-build switched off via --settings

Everything else (your other hooks, skills, CLAUDE.md, MCP servers) is present
in both arms, so the difference is Prism's. The worktree directory is named
after the repo so Prism's indexed-project gate matches. Runs alternate arms
to spread cache warm-up and API drift evenly.

Output: one JSON line per run in --out (default ab-results.jsonl) and a
markdown summary on stdout. Each run makes real, billed API calls.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ARMS = ("prism", "baseline")
SEARCH_TOOLS = {"Read", "Grep", "Glob"}


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout


def arm_env_and_args(arm: str) -> tuple[dict[str, str], list[str]]:
    env = dict(os.environ)
    if arm == "baseline":
        env["PRISM_CLAUDE_CODE_DISABLED"] = "1"
        return env, ["--settings", json.dumps({"skillOverrides": {"prism-build": "off"}})]
    env.pop("PRISM_CLAUDE_CODE_DISABLED", None)
    return env, []


def find_transcript(session_id: str) -> Path | None:
    projects = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "projects"
    matches = list(projects.glob(f"*/{session_id}.jsonl"))
    return matches[0] if matches else None


def subagent_transcripts(transcript: Path | None) -> list[Path]:
    """Subagents (Agent/Explore) write their own transcripts next to the
    session's; their tokens are in total_cost_usd but not in `usage`."""
    return sorted(transcript.with_suffix("").joinpath("subagents").glob("*.jsonl")) if transcript else []


def _assistant_entries(path: Path):
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue
        if entry.get("type") == "assistant" and isinstance(entry.get("message"), dict):
            yield entry["message"]


def tool_counts(transcripts: list[Path]) -> dict[str, int]:
    """Tool calls by name, each tool_use id counted once (a message's lines
    repeat across content blocks)."""
    counts: dict[str, int] = {}
    seen: set[str] = set()
    for path in transcripts:
        for message in _assistant_entries(path):
            for block in message.get("content") or []:
                if isinstance(block, dict) and block.get("type") == "tool_use" and block.get("id") not in seen:
                    seen.add(block.get("id"))
                    counts[block.get("name", "?")] = counts.get(block.get("name", "?"), 0) + 1
    return counts


def subagent_usage(paths: list[Path]) -> dict[str, int]:
    """Token usage across subagent transcripts, each message.id counted once."""
    totals = {"input_tokens": 0, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0, "output_tokens": 0}
    seen: set[str] = set()
    for path in paths:
        for message in _assistant_entries(path):
            usage = message.get("usage")
            if not isinstance(usage, dict) or message.get("id") in seen:
                continue
            seen.add(message.get("id"))
            for key in totals:
                totals[key] += int(usage.get(key) or 0)
    return totals


def diff_lines(worktree: Path) -> int:
    git(worktree, "add", "-A")
    total = 0
    for line in git(worktree, "diff", "--cached", "--numstat").splitlines():
        added, removed, _ = line.split("\t", 2)
        if added != "-":
            total += int(added) + int(removed)
    return total


def memory_dir(repo: Path) -> Path:
    """Claude Code's auto-memory folder for a repo. Worktrees share the main
    checkout's, so a memory one run saves is read by every later run."""
    projects = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "projects"
    return projects / re.sub(r"[^A-Za-z0-9]", "-", str(repo)) / "memory"


def run_once(args: argparse.Namespace, task: dict, arm: str, run: int, scratch: Path) -> dict:
    worktree = scratch / f"{task['id']}-{arm}-{run}" / args.repo.name
    worktree.parent.mkdir(parents=True)
    git(args.repo, "worktree", "add", "--detach", str(worktree), "HEAD")
    memories = memory_dir(args.repo)
    memories_before = set(memories.rglob("*")) if memories.exists() else set()
    try:
        env, extra = arm_env_and_args(arm)
        # A multi-turn task ("prompts") is one session: every turn after the
        # first resumes it. Each claude -p call reports only its own turn's
        # cost and usage, so they are summed.
        prompts = task.get("prompts") or [task["prompt"]]
        usage: dict[str, int] = {}
        cost, num_turns, wall, error = 0.0, 0, 0.0, None
        result: dict = {}
        ok = True
        for i, prompt in enumerate(prompts):
            cmd = [args.claude, "-p", prompt, "--output-format", "json", "--permission-mode", args.permission_mode, *extra]
            if i:
                cmd += ["--resume", result["session_id"]]
            if args.model:
                cmd += ["--model", args.model]
            if args.max_budget_usd:
                cmd += ["--max-budget-usd", str(args.max_budget_usd)]
            cmd += args.claude_args
            started = time.monotonic()
            proc = subprocess.run(cmd, cwd=worktree, env=env, capture_output=True, text=True, timeout=args.timeout)
            wall += time.monotonic() - started
            try:
                result = json.loads(proc.stdout)
            except json.JSONDecodeError:
                result = {"is_error": True, "result": (proc.stderr or proc.stdout)[-500:]}
            cost += result.get("total_cost_usd") or 0.0
            num_turns += result.get("num_turns") or 0
            for key, n in (result.get("usage") or {}).items():
                if isinstance(n, int):
                    usage[key] = usage.get(key, 0) + n
            if result.get("is_error") or proc.returncode != 0 or not result.get("session_id"):
                ok = False
                error = f"turn {i + 1}: " + (proc.stderr or str(result.get("result")) or "")[-300:]
                break

        transcript = find_transcript(result.get("session_id", ""))
        subagents = subagent_transcripts(transcript)
        for key, n in subagent_usage(subagents).items():
            usage[key] = (usage.get(key) or 0) + n
        tools = tool_counts(([transcript] if transcript else []) + subagents)
        check_passed = None
        if task.get("check"):
            check = subprocess.run(task["check"], shell=True, cwd=worktree, capture_output=True, text=True, timeout=args.timeout)
            check_passed = check.returncode == 0
        return {
            "task": task["id"], "arm": arm, "run": run,
            "ok": ok,
            "check_passed": check_passed,
            "cost_usd": cost,
            "input_tokens": usage.get("input_tokens", 0),
            "cache_creation_tokens": usage.get("cache_creation_input_tokens", 0),
            "cache_read_tokens": usage.get("cache_read_input_tokens", 0),
            "output_tokens": usage.get("output_tokens", 0),
            "turns": num_turns,
            "user_turns": len(prompts),
            "seconds": round(wall, 1),
            "search_calls": sum(n for name, n in tools.items() if name in SEARCH_TOOLS),
            "prism_calls": sum(n for name, n in tools.items() if name.startswith("mcp__prism__")),
            "tool_calls": tools,
            "diff_lines": diff_lines(worktree),
            "session_id": result.get("session_id"),
            "error": error,
        }
    finally:
        git(args.repo, "worktree", "remove", "--force", str(worktree))
        # Runs must not leak into each other through auto-memory.
        for path in sorted(set(memories.rglob("*")) - memories_before, reverse=True) if memories.exists() else []:
            path.unlink() if path.is_file() else path.rmdir()


METRICS = (
    ("total tokens", lambda r: r["input_tokens"] + r["cache_creation_tokens"] + r["cache_read_tokens"] + r["output_tokens"]),
    ("output tokens", lambda r: r["output_tokens"]),
    ("cost $", lambda r: r["cost_usd"] or 0.0),
    ("turns", lambda r: r["turns"] or 0),
    ("seconds", lambda r: r["seconds"]),
    ("Read/Grep/Glob", lambda r: r["search_calls"]),
    ("prism tool calls", lambda r: r["prism_calls"]),
    ("diff lines", lambda r: r["diff_lines"]),
)


def summarize(rows: list[dict]) -> str:
    """Median per task and arm, then the median of per-task ratios -- one
    huge task can't dominate the headline the way a pooled mean would."""
    tasks = sorted({r["task"] for r in rows})
    out = ["| metric | baseline | prism | change |", "|---|--:|--:|--:|"]
    for label, fn in METRICS:
        per_arm = {arm: [] for arm in ARMS}
        ratios = []
        for t in tasks:
            meds = {}
            for arm in ARMS:
                vals = [fn(r) for r in rows if r["task"] == t and r["arm"] == arm and r["ok"]]
                if vals:
                    meds[arm] = statistics.median(vals)
                    per_arm[arm].append(meds[arm])
            if len(meds) == 2 and meds["baseline"]:
                ratios.append(meds["prism"] / meds["baseline"])
        base = statistics.median(per_arm["baseline"]) if per_arm["baseline"] else 0
        prism = statistics.median(per_arm["prism"]) if per_arm["prism"] else 0
        change = f"{(statistics.median(ratios) - 1) * 100:+.0f}%" if ratios else "n/a"
        fmt = (lambda v: f"{v:.3f}") if label == "cost $" else (lambda v: f"{v:,.0f}")
        out.append(f"| {label} | {fmt(base)} | {fmt(prism)} | {change} |")

    checked = [r for r in rows if r["check_passed"] is not None]
    if checked:
        out.append("")
        for arm in ARMS:
            arm_rows = [r for r in checked if r["arm"] == arm]
            out.append(f"{arm}: checks passed {sum(r['check_passed'] for r in arm_rows)}/{len(arm_rows)}")
    failed = [r for r in rows if not r["ok"]]
    if failed:
        out.append(f"\n{len(failed)} run(s) errored and are excluded: " + ", ".join(f"{r['task']}/{r['arm']}/{r['run']}" for r in failed))
    out.append(f"\n{len(tasks)} task(s), medians per task, change = median of per-task prism/baseline ratios.")
    return "\n".join(out)


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--repo", type=Path, required=True, help="git repo Prism has indexed (dir name must match the Prism project)")
    p.add_argument("--tasks", type=Path, required=True)
    p.add_argument("--runs", type=int, default=3)
    p.add_argument("--arms", default="prism,baseline")
    p.add_argument("--model")
    p.add_argument("--max-budget-usd", type=float, help="per-run spend cap passed to claude")
    p.add_argument("--permission-mode", default="acceptEdits")
    p.add_argument("--timeout", type=int, default=900, help="seconds per run")
    p.add_argument("--out", type=Path, default=Path("ab-results.jsonl"))
    p.add_argument("--claude", default=os.environ.get("CLAUDE_BIN", "claude"))
    p.add_argument("--summarize-only", action="store_true", help="re-print the summary from --out without running")
    p.add_argument("claude_args", nargs="*", help="extra args for claude, after --")
    args = p.parse_args()

    if args.summarize_only:
        print(summarize([json.loads(l) for l in args.out.read_text().splitlines() if l.strip()]))
        return 0

    args.repo = args.repo.resolve()
    if not shutil.which(args.claude):
        sys.exit(f"claude CLI not found: {args.claude}")
    if git(args.repo, "status", "--porcelain").strip():
        print("note: uncommitted changes in --repo are NOT in the worktrees; runs use HEAD", file=sys.stderr)
    tasks = json.loads(args.tasks.read_text())
    arms = [a.strip() for a in args.arms.split(",") if a.strip() in ARMS]

    rows: list[dict] = []
    with tempfile.TemporaryDirectory(prefix="prism-ab-") as scratch, args.out.open("a") as out:
        for run in range(args.runs):
            for task in tasks:
                order = arms if (run % 2 == 0) else list(reversed(arms))
                for arm in order:
                    print(f"[{task['id']}] {arm} run {run + 1}/{args.runs}: {shlex.quote((task.get('prompts') or [task.get('prompt', '')])[0][:60])}", file=sys.stderr)
                    row = run_once(args, task, arm, run, Path(scratch))
                    rows.append(row)
                    out.write(json.dumps(row) + "\n")
                    out.flush()
    print(summarize(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())
