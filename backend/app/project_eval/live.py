"""Live oracles via the Redis RPC bridge. Never mock the user's backend."""

from __future__ import annotations

import ipaddress
import time
from typing import Any
from uuid import UUID

from app.config import settings
from app.context.live_fs import _reject_unsafe, _resolve_device_id
from app.core.logging import get_logger
from app.project_eval.rpc_bridge import worker_call
from app.project_eval.schemas import Candidate, EvidenceSpan, FindingDraft
from app.project_eval.verify import indexed_path_in_output, stamp_fingerprint
from app.services.agent_rpc_client import AgentOfflineError, AgentRpcError

logger = get_logger(__name__)

CLI_BLOCKED_SCRIPTS = frozenset({"start", "dev", "serve"})
RAN_NOTES = frozenset({"passed", "failed"})


class LiveDeadline:
    """Skip later oracles before the job wait_for can interrupt mutate."""

    def __init__(self, job_timeout_sec: int) -> None:
        self.deadline = time.monotonic() + max(30.0, float(job_timeout_sec) - 15.0)
        self.skipped: list[str] = []

    def remaining(self) -> float:
        return self.deadline - time.monotonic()

    def allow(self, name: str, need_sec: float) -> bool:
        if self.remaining() < float(need_sec):
            self.skipped.append(name)
            return False
        return True


def payload_kind(payload: dict[str, Any] | None) -> str:
    if not payload:
        return ""
    if payload.get("unknown_rpc"):
        return "unknown_rpc"
    if payload.get("skipped") or payload.get("kind") == "skipped":
        return "skipped"
    kind = str(payload.get("kind") or "")
    if payload.get("timed_out") or kind == "timeout":
        return "timeout"
    if kind in {"race", "sanitizer", "oom", "fail", "ok"}:
        return kind
    if payload.get("ok"):
        return "ok"
    return "fail"


def is_loopback_url(url: str) -> bool:
    raw = (url or "").strip()
    if not raw:
        return False
    if "://" not in raw:
        host = raw.split("/")[0].split(":")[0].strip("[]")
    else:
        from urllib.parse import urlparse

        parsed = urlparse(raw)
        host = (parsed.hostname or "").strip("[]")
    if not host:
        return False
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def force_loopback(url: str) -> str | None:
    from urllib.parse import urlparse

    raw = (url or "").strip()
    if not raw:
        return None
    if "://" not in raw:
        if is_loopback_url("http://" + raw):
            return "http://" + raw
        return None
    parsed = urlparse(raw)
    if not is_loopback_url(raw):
        port = f":{parsed.port}" if parsed.port else ""
        path = parsed.path or "/"
        query = f"?{parsed.query}" if parsed.query else ""
        return f"http://127.0.0.1{port}{path}{query}"
    return raw


def join_loopback_url(raw: str, bases: list[str] | None = None) -> str | None:
    """Path-only OpenAPI routes need a listen/loopback base or they never probe."""
    text = (raw or "").strip()
    if not text:
        return None
    forced = force_loopback(text)
    if forced and is_loopback_url(forced):
        return forced
    if not text.startswith("/"):
        return None
    for base in bases or []:
        rooted = force_loopback(str(base or "").strip())
        if not rooted or not is_loopback_url(rooted):
            continue
        joined = rooted.rstrip("/") + text
        out = force_loopback(joined)
        if out and is_loopback_url(out):
            return out
    return None


def cli_argv_from_script(script: str) -> list[str] | None:
    """Split a package.json script into argv. Do not exec the raw string as argv[0]."""
    import shlex

    text = (script or "").strip()
    if not text:
        return None
    try:
        parts = shlex.split(text, posix=True)
    except ValueError:
        parts = text.split()
    parts = [p for p in parts if p]
    if not parts:
        return None
    return parts


def cli_argv_allowed(argv: list[str] | None) -> bool:
    if not argv:
        return False
    if len(argv) >= 3 and argv[1] == "run" and argv[2] in CLI_BLOCKED_SCRIPTS:
        return False
    if len(argv) >= 2 and argv[0] in {"npm", "npx", "pnpm", "yarn"} and argv[1] in CLI_BLOCKED_SCRIPTS:
        return False
    return True


def listen_bases_from_candidates(candidates: list[Candidate]) -> list[str]:
    bases: list[str] = []
    seen: set[str] = set()
    for cand in candidates:
        listen = str((cand.extra or {}).get("listen") or "")
        forced = force_loopback(listen) if listen else None
        if forced and is_loopback_url(forced) and forced not in seen:
            seen.add(forced)
            bases.append(forced)
    return bases


async def resolve_device(project: Any, user_id: UUID | None, session: Any) -> UUID | None:
    return await _resolve_device_id(project, user_id, session)


async def call_agent(
    device_id: UUID,
    rpc_type: str,
    params: dict[str, Any],
    timeout: float | None = None,
) -> dict[str, Any] | None:
    try:
        return await worker_call(
            device_id=device_id, rpc_type=rpc_type, params=params, timeout=timeout
        )
    except (AgentOfflineError, AgentRpcError, TimeoutError, OSError) as exc:
        msg = str(exc)
        if "unknown request type" in msg:
            return {
                "ok": True,
                "skipped": True,
                "kind": "skipped",
                "unknown_rpc": True,
                "error": msg,
            }
        logger.info("project_eval.live.unavailable", rpc=rpc_type, error=msg)
        return None


def _oracle_hits(
    payload: dict[str, Any],
    indexed_paths: list[str],
    *,
    title: str,
    body: str,
    live_source: str,
    area: str = "live",
    candidate_kind: str = "stack_frame",
) -> list[FindingDraft]:
    stdout = str(payload.get("stdout") or "") + "\n" + str(payload.get("stderr") or "")
    hits = indexed_path_in_output(indexed_paths, stdout)
    out: list[FindingDraft] = []
    for path, line in hits:
        loc = line or 1
        out.append(
            FindingDraft(
                title=f"{title} at {path}:{loc}",
                body=body,
                severity="high",
                area=area,
                verdict="fail",
                candidate_kind=candidate_kind,
                evidence=[EvidenceSpan(path=path, start_line=loc, end_line=loc, snippet="")],
                how_to_verify="Re-run the same live oracle and confirm the diagnostic at this path:line.",
                stage="live",
                live_source=live_source,
                signal="oracle",
            )
        )
        stamp_fingerprint(out[-1])
    return out


def oracle_from_typecheck(
    payload: dict[str, Any] | None,
    indexed_paths: list[str],
) -> list[FindingDraft]:
    if not payload:
        return []
    kind = payload_kind(payload)
    if kind in {"skipped", "ok", "timeout", "unknown_rpc"}:
        return []
    return _oracle_hits(
        payload,
        indexed_paths,
        title="Typecheck failed",
        body="Compiler/typecheck diagnostic mapped to an indexed path.",
        live_source="typecheck",
    )


def oracle_from_tests(
    payload: dict[str, Any] | None,
    indexed_paths: list[str],
    *,
    retry_payload: dict[str, Any] | None = None,
) -> tuple[list[FindingDraft], str]:
    """Flaky: disagree between first and retry → unknown."""
    if not payload:
        return [], "tests_unavailable"
    kind = payload_kind(payload)
    if kind == "skipped":
        return [], "skipped"
    # Pytest ABI: exit 5 / collect-empty is not a run. Go empty is exit 0 + empty_suite → passed_empty.
    if int(payload.get("exit_code") or 0) == 5:
        return [], "collected_empty"
    if payload.get("empty_suite") and kind != "ok":
        return [], "collected_empty"
    if retry_payload is not None:
        second = payload_kind(retry_payload)
        if kind != second:
            return [], "flaky"
        payload = retry_payload if second != "ok" else payload
        kind = payload_kind(payload)
    if kind == "timeout":
        hits = _oracle_hits(
            payload,
            indexed_paths,
            title="Hang",
            body="Project tests timed out twice. Engine session timeout is not a crash.",
            live_source="hang",
        )
        return hits, "timeout"
    if kind == "ok":
        if payload.get("empty_suite"):
            return [], "passed_empty"
        return [], "passed"
    live_source = "race" if kind == "race" else ("tests" if kind == "fail" else kind)
    area = "tests" if live_source == "tests" else "live"
    hits = _oracle_hits(
        payload,
        indexed_paths,
        title="Test failure" if live_source == "tests" else live_source.capitalize(),
        body="Live runner output mapped to an indexed path.",
        live_source=live_source,
        area=area,
    )
    if hits:
        return hits, "failed"
    return [], "failed_unmapped"


def tests_actually_ran(tests_note: str) -> bool:
    """Collect-only / skip / timeout / empty suite are not a test run. Mutation needs a real run."""
    return tests_note in RAN_NOTES


def oracle_from_fuzz(
    payload: dict[str, Any] | None,
    indexed_paths: list[str],
    fallback_path: str,
) -> list[FindingDraft]:
    if not payload:
        return []
    kind = payload_kind(payload)
    if kind in {"skipped", "timeout", "unknown_rpc", "ok", ""}:
        return []
    if payload.get("reproduced") is False:
        return []
    hits = _oracle_hits(
        payload,
        indexed_paths,
        title="Fuzz crash",
        body="Existing fuzz target crashed and reproduced on the current tree.",
        live_source="fuzz",
    )
    if hits:
        return hits
    if not fallback_path:
        return []
    draft = FindingDraft(
        title="Fuzz crash (unmapped stack)",
        body="An existing fuzz target crashed. Stack did not map to an indexed path:line, so this is unknown.",
        severity="medium",
        area="live",
        verdict="unknown",
        candidate_kind="stack_frame",
        evidence=[EvidenceSpan(path=fallback_path, start_line=1, end_line=1, snippet="")],
        how_to_verify="Re-run the fuzz target with the saved crashing input.",
        stage="live",
        live_source="fuzz",
    )
    stamp_fingerprint(draft)
    return [draft]


def cli_timeout_unknown_draft(path: str) -> FindingDraft:
    draft = FindingDraft(
        title="CLI probe timed out",
        body="The CLI started then hit the eval timeout. Long-lived processes are unknown, not a fail.",
        severity="medium",
        area="live",
        verdict="unknown",
        candidate_kind="cli_entrypoint",
        evidence=[EvidenceSpan(path=path, start_line=1, end_line=1, snippet="")],
        how_to_verify="Run the same argv locally. If it is a server, it should not be probed as a CLI.",
        stage="live",
        live_source="cli",
    )
    stamp_fingerprint(draft)
    return draft


def hang_unknown_draft(path: str) -> FindingDraft:
    draft = FindingDraft(
        title="Tests timed out",
        body="The project's tests hit the eval timeout. No indexed path:line in the truncated output, so this is not a proven hang.",
        severity="medium",
        area="live",
        verdict="unknown",
        candidate_kind="stack_frame",
        evidence=[EvidenceSpan(path=path, start_line=1, end_line=1, snippet="")],
        how_to_verify="Re-run the test command locally with a longer timeout and inspect where it blocks.",
        stage="live",
        live_source="hang",
    )
    stamp_fingerprint(draft)
    return draft


def perf_unknown_draft(path: str, body: str) -> FindingDraft:
    draft = FindingDraft(
        title="Slower than last eval",
        body=body,
        severity="info",
        area="live",
        verdict="unknown",
        candidate_kind="stack_frame",
        evidence=[EvidenceSpan(path=path, start_line=1, end_line=1, snippet="")],
        how_to_verify="Compare this run's test/http timings with the previous completed eval. No stack was mapped, so this is not a fail.",
        stage="live",
        live_source="perf",
    )
    stamp_fingerprint(draft)
    return draft


def body_matches_schema(body: str | None, schema: dict[str, Any] | None) -> bool | None:
    if not schema:
        return None
    import json

    try:
        data = json.loads(body or "")
    except json.JSONDecodeError:
        return False
    if schema.get("type") == "object":
        if not isinstance(data, dict):
            return False
        required = schema.get("required") or []
        return all(isinstance(key, str) and key in data for key in required)
    return True


def oracle_from_http(payload: dict[str, Any] | None, path: str) -> FindingDraft | None:
    if not payload:
        return None
    if payload.get("refused") or payload.get("timeout"):
        return None
    connected = bool(payload.get("connected"))
    status = int(payload.get("status") or 0)
    schema_ok = payload.get("schema_ok")
    if not connected:
        return None
    if status >= 500 or schema_ok is False:
        finding = FindingDraft(
            title=f"HTTP oracle failed ({status or 'schema'})",
            body="Loopback probe connected, then observed ≥500 or schema mismatch.",
            severity="critical",
            area="live",
            verdict="fail",
            candidate_kind="http_entrypoint",
            evidence=[EvidenceSpan(path=path, start_line=1, end_line=1, snippet="")],
            how_to_verify="Hit the loopback URL and confirm the status/schema failure.",
            stage="live",
            live_source="http",
            signal="oracle",
        )
        stamp_fingerprint(finding)
        return finding
    return None


def oracle_from_parallel_http(
    sequential: list[dict[str, Any]],
    parallel: list[dict[str, Any]],
    path: str,
) -> FindingDraft | None:
    seq_n = [r for r in sequential if r.get("connected")]
    par_n = [r for r in parallel if isinstance(r, dict)]
    if len(seq_n) < 1 or len(par_n) < 2:
        return None
    seq_5xx = sum(1 for r in seq_n if int(r.get("status") or 0) >= 500) / len(seq_n)
    par_conn = [r for r in par_n if r.get("connected")]
    if not par_conn:
        return None
    par_5xx = sum(1 for r in par_conn if int(r.get("status") or 0) >= 500) / len(par_conn)
    seq_hang = sum(1 for r in sequential if r.get("timeout")) / max(len(sequential), 1)
    par_hang = sum(1 for r in par_n if r.get("timeout")) / max(len(par_n), 1)
    if par_5xx <= seq_5xx + 0.25 and par_hang <= seq_hang + 0.25:
        return None
    finding = FindingDraft(
        title="Parallel loopback GET error rate exceeded sequential baseline",
        body="Same GET URLs under concurrency produced more 5xx or timeouts than this run's sequential probes.",
        severity="high",
        area="live",
        verdict="fail",
        candidate_kind="http_entrypoint",
        evidence=[EvidenceSpan(path=path, start_line=1, end_line=1, snippet="")],
        how_to_verify="Replay the same loopback GETs concurrently and compare 5xx/timeout rates to sequential.",
        stage="live",
        live_source="http",
        signal="oracle",
    )
    stamp_fingerprint(finding)
    return finding


def probe_urls_from_candidates(candidates: list[Candidate], extra: list[str], *, max_urls: int) -> list[str]:
    urls: list[str] = []
    seen: set[str] = set()
    bases = listen_bases_from_candidates(candidates)
    for cand in candidates:
        listen = str((cand.extra or {}).get("listen") or "")
        forced = join_loopback_url(listen, bases) if listen else None
        if forced and is_loopback_url(forced) and forced not in seen:
            seen.add(forced)
            urls.append(forced)
    for raw in extra:
        forced = join_loopback_url(raw, bases)
        if forced and is_loopback_url(forced) and forced not in seen:
            seen.add(forced)
            urls.append(forced)
        if len(urls) >= max_urls:
            break
    return urls[:max_urls]


async def git_changed_files(device_id: UUID, project_id: UUID, base_ref: str) -> dict[str, Any] | None:
    _reject_unsafe(base_ref)
    return await call_agent(
        device_id,
        "git_changed_files",
        {"project_id": str(project_id), "base_ref": base_ref},
        timeout=30,
    )
