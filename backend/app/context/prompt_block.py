"""Renders an AssembledContext into the same '[Prism context ...]' evidence
block the ChatGPT/Claude browser extensions inject into the compose box
(ported from extension-claude/content/claude-content.js:formatContextBlock),
so chat, enhance-prompt, and the extensions all present evidence identically.
"""

from __future__ import annotations

from typing import Any

_DEFAULT_INSTRUCTIONS = (
    "Answer ONLY using the Prism evidence below. Cite file paths and line ranges. "
    "If evidence is thin, say so — do not invent modules."
)

_RUNTIME_LEAD_INSTRUCTIONS = (
    "When RUNTIME EVIDENCE is present: answer in incident mode — lead with the "
    "matching live/memory log cause (message, status, route, exception); open only "
    "the code paths those cards point at; do not catalog every validation branch as "
    "equal alternatives; never claim runtime logs are missing while this section exists."
)

_METRICS_LEAD_INSTRUCTIONS = (
    "When LIVE METRICS is present: lead with those Grafana/Prometheus series, "
    "alerts, and known dashboards (title + UID + panels). Cite label + last value "
    "for live numbers; cite dashboard title/UID/panel titles for inventory asks. "
    "Rates and windowed increases are not exact lifetime counters; handler-scoped "
    "counts only when a path-filtered series is present. Never claim you lack live "
    "monitoring access while this section exists. Do not read dashboard JSON from "
    "git when this section already lists dashboards/panels."
)

_ANSWERABILITY_TIMEOUT_REASONS = frozenset(
    {
        "judge_timeout_degraded",
        "llm_timeout_heuristic_fallback",
        "llm_empty_heuristic_fallback",
    }
)


def format_context_block(data: dict[str, Any]) -> str:
    symbols = data.get("symbols") or []
    memories = data.get("memories") or []
    pack = data.get("pack") or {}
    definitions_raw = pack.get("definitions") or []
    log_events = _log_events_from_context(data)
    metrics = _metrics_from_context(data)
    has_metrics = _metrics_section_worth_rendering(metrics)

    if (
        not symbols
        and not memories
        and not definitions_raw
        and not log_events
        and not has_metrics
    ):
        return ""

    instructions = data.get("instructions") or _DEFAULT_INSTRUCTIONS
    if log_events:
        instructions = f"{instructions} {_RUNTIME_LEAD_INSTRUCTIONS}"
    if has_metrics:
        instructions = f"{instructions} {_METRICS_LEAD_INSTRUCTIONS}"
    confidence = data.get("confidence")
    answerability = data.get("answerability") or {}
    scaffold_mode = data.get("mode") == "scaffold"
    ans_reason = str(answerability.get("reason") or answerability.get("llm_reason") or "")
    # Timeout degrade must not paint the header "insufficient" by itself.
    show_insufficient = (
        answerability.get("answerable") is False
        and ans_reason not in _ANSWERABILITY_TIMEOUT_REASONS
    )

    conf = f"confidence={confidence:.2f}" if isinstance(confidence, (int, float)) else None
    header_bits = [
        b
        for b in [
            data.get("project_name"),
            f"class={data['query_class']}" if data.get("query_class") else None,
            conf,
            "logs" if log_events else None,
            "metrics" if has_metrics else None,
            "incident" if log_events or has_metrics else None,
            "mode=scaffold" if scaffold_mode else (
                "insufficient" if show_insufficient else None
            ),
        ]
        if b
    ]

    def _render_symbol(s: dict[str, Any]) -> str:
        header = (
            f"- {s.get('qualified_name')} ({s.get('file_path')}:{s.get('lines')})"
            + (f" — {s['summary']}" if s.get("summary") else "")
        )
        code = s.get("code")
        return f"{header}\n```\n{code}\n```" if code else header

    docs_symbols = []
    shared_symbols = []
    analogous_symbols = []
    if scaffold_mode:
        for s in symbols:
            channels = s.get("match_channels") or []
            if "scaffold_docs" in channels:
                docs_symbols.append(s)
            elif "scaffold_shared" in channels:
                shared_symbols.append(s)
            else:
                analogous_symbols.append(s)
        evidence = [_render_symbol(s) for s in analogous_symbols[:10]]
    else:
        evidence = [_render_symbol(s) for s in symbols[:10]]

    definitions = []
    for d in definitions_raw[:8]:
        header = (
            f"- {d.get('qualified_name') or d.get('kind') or 'def'} "
            f"({d.get('file_path')}:{d.get('start_line')}-{d.get('end_line')})"
        )
        chunk_text = d.get("chunk_text")
        definitions.append(f"{header}\n```\n{chunk_text}\n```" if chunk_text else header)

    coverage = pack.get("coverage") or {}
    uncovered = [
        f"- {u}"
        for u in (coverage.get("uncovered_entities") or answerability.get("missing_entities") or [])[:6]
    ]
    uncovered_obl = []
    for u in (coverage.get("uncovered_obligations") or answerability.get("uncovered_obligations") or [])[:6]:
        if isinstance(u, str):
            uncovered_obl.append(f"- {u}")
        else:
            desc = u.get("description")
            uncovered_obl.append(f"- {u.get('id') or '?'}" + (f": {desc}" if desc else ""))

    memory_lines = []
    for m in memories[:5]:
        who = f"[{m['provider']}] " if m.get("provider") else ""
        if m.get("kind") == "fact" or m.get("fact_text"):
            memory_lines.append(f"- FACT: {who}{m.get('fact_text') or m.get('text') or ''}")
        else:
            body = m.get("response_summary") or m.get("query_text") or ""
            memory_lines.append(f"- prior Q: {who}{body}")

    work_lines = []
    for w in (data.get("work_items") or [])[:4]:
        if w.get("kind") == "work_code_target":
            reason = f" ({w['reason']})" if w.get("reason") else ""
            work_lines.append(f"- code target: {w.get('file_path') or '?'}{reason}")
        else:
            status = f" [{w['status']}]" if w.get("status") else ""
            work_lines.append(f"- {w.get('key') or 'work'}: {w.get('title') or ''}{status}")
            # Add freshness warning if stale
            sync_lag = w.get("sync_lag_seconds", 0)
            if sync_lag > 3600:
                hours = int(sync_lag / 3600)
                work_lines.append(f"  ⚠️ Last synced {hours}h ago — may be stale")

    # Add contradictions
    contradictions = data.get("contradictions", [])
    contradiction_lines = []
    if contradictions:
        contradiction_lines.append("⚠️ CONTRADICTIONS:")
        for contradiction in contradictions[:3]:
            contradiction_lines.append(f"- {contradiction}")

    warnings = [f"- {w}" for w in (data.get("warnings") or [])[:4]]

    fact_lines = [m for m in memory_lines if "FACT:" in m]
    prior_lines = [m for m in memory_lines if "FACT:" not in m]

    evidence_label = "ANALOGOUS EXISTING FEATURES" if scaffold_mode else "PRIMARY EVIDENCE"
    # Put RUNTIME EVIDENCE / LIVE METRICS immediately after RULES so incident
    # answers lead with observability, not a static code tour.
    runtime_section = _format_runtime_evidence_section(data, log_events)
    metrics_section = _format_metrics_section(metrics) if has_metrics else None
    sections = [
        f"RULES: {instructions}",
        runtime_section,
        metrics_section,
        f"{evidence_label}:\n" + "\n\n".join(evidence) if evidence else None,
        f"DEFINITIONS (followed):\n" + "\n\n".join(definitions) if definitions else None,
    ]
    if scaffold_mode:
        sections.append(
            "SHARED UTILITIES & TYPES:\n" + "\n\n".join(_render_symbol(s) for s in shared_symbols[:8])
            if shared_symbols
            else None
        )
        sections.append(
            "PROJECT CONVENTIONS / DOCS:\n" + "\n\n".join(_render_symbol(s) for s in docs_symbols[:6])
            if docs_symbols
            else None
        )
    else:
        sections.append(f"UNCOVERED ENTITIES:\n" + "\n".join(uncovered) if uncovered else None)
        sections.append(f"UNCOVERED OBLIGATIONS:\n" + "\n".join(uncovered_obl) if uncovered_obl else None)
    sections.extend(
        [
            f"VERIFIED FACTS (Prism memory):\n" + "\n".join(fact_lines) if fact_lines else None,
            f"RELATED PRIOR QUERIES (not authoritative):\n" + "\n".join(prior_lines) if prior_lines else None,
            f"RELATED WORK:\n" + "\n".join(work_lines) if work_lines else None,
            "\n".join(contradiction_lines) if contradiction_lines else None,
            f"WARNINGS:\n" + "\n".join(warnings) if warnings else None,
        ]
    )
    sections = [s for s in sections if s]

    return (
        f"\n\n[Prism context — {' | '.join(header_bits)}]\n"
        + "\n\n".join(sections)
        + "\n[/Prism context]\n\n"
    )


def _log_events_from_context(data: dict[str, Any]) -> list[dict[str, Any]]:
    """Prefer top-level log_events; fall back to pack.runtime_evidence cards."""
    events = data.get("log_events")
    if isinstance(events, list) and events:
        return [e for e in events if isinstance(e, dict)]
    pack = data.get("pack") or {}
    runtime = pack.get("runtime_evidence") if isinstance(pack, dict) else None
    if isinstance(runtime, dict):
        nested = runtime.get("log_events")
        if isinstance(nested, list) and nested:
            return [e for e in nested if isinstance(e, dict)]
    return []


def _format_runtime_evidence_section(
    data: dict[str, Any], log_events: list[dict[str, Any]]
) -> str | None:
    """Render log cards so chat/MCP see the same runtime evidence as GPT APIs."""
    if not log_events:
        return None
    from app.work.recall.log_events import format_log_events_markdown

    body = format_log_events_markdown(log_events, limit=8)
    pack = data.get("pack") or {}
    runtime = pack.get("runtime_evidence") if isinstance(pack, dict) else None
    quality_note = None
    if isinstance(runtime, dict):
        eq = runtime.get("evidence_quality")
        if isinstance(eq, dict) and (eq.get("weak") or 0) > 0:
            quality_note = (
                "Note: some log cards are weak (little/no stack or route); "
                "prefer live cards and confirm against code."
            )
        elif runtime.get("weak_evidence"):
            quality_note = (
                "Note: log evidence is weak overall; confirm against code "
                "before asserting a root cause."
            )
    parts = [
        "RUNTIME EVIDENCE (application logs):",
        "Answer shape: lead with the matching live/memory card as the cause; "
        "cite provider/source + message/exception; then cite only the code those "
        "cards implicate. Do not list every raise/validation path as an equal "
        "possibility, and do not say logs are unavailable.",
        body,
    ]
    if quality_note:
        parts.append(quality_note)
    return "\n".join(parts)


def _metrics_from_context(data: dict[str, Any]) -> dict[str, Any] | None:
    """Prefer pack.metrics; fall back to retrieval_trace.metrics."""
    pack = data.get("pack") or {}
    if isinstance(pack, dict):
        nested = pack.get("metrics")
        if isinstance(nested, dict) and nested:
            return nested
    trace = data.get("retrieval_trace") or {}
    if isinstance(trace, dict):
        nested = trace.get("metrics")
        if isinstance(nested, dict) and nested:
            return nested
    return None


def _metrics_section_worth_rendering(metrics: dict[str, Any] | None) -> bool:
    if not metrics:
        return False
    if metrics.get("live_metrics") or metrics.get("alerts"):
        return True
    if (
        metrics.get("dashboards")
        or metrics.get("matched_panels")
        or metrics.get("panel_queries")
        or metrics.get("datasource_health")
    ):
        return True
    # Surface connection/query failures so the model does not invent "no access".
    if metrics.get("live_error") or metrics.get("status") in {
        "not_connected",
        "empty",
        "alerts_only",
        "error",
        "live_metrics",
        "dashboard_digest",
        "datasource_health",
    }:
        return True
    return bool(metrics.get("connected") is False or metrics.get("note"))


def _format_metrics_section(metrics: dict[str, Any]) -> str:
    """Render Grafana/Prometheus live series + alerts for chat/MCP."""
    status = metrics.get("status") or "unknown"
    parts = [
        "LIVE METRICS (Grafana / Prometheus):",
        "Answer shape: lead with these series/alerts when the user asked about "
        "rates, latency, 5xx, or SLOs (cite handler/path label + last value). For "
        "dashboard inventory (title/UID/panels), lead with known dashboards and "
        "dashboard panels below — do not open grafana/*.json in git while they "
        "are listed. Do not curl Prometheus/Grafana via Shell "
        "(localhost:9090/:3000) — this section (or mcp__prism__metrics / "
        "query_metrics) is the same API. Do not claim you lack live monitoring "
        "access while this section exists.",
        f"status={status}"
        + (f" | provider={metrics['provider']}" if metrics.get("provider") else "")
        + (
            f" | datasource={metrics['datasource_uid']}"
            if metrics.get("datasource_uid")
            else ""
        ),
    ]
    if metrics.get("dashboard_url"):
        parts.append(f"dashboard: {metrics['dashboard_url']}")
    if metrics.get("catalog_note"):
        parts.append(f"catalog: {metrics['catalog_note']}")
    if metrics.get("live_error") and status not in {
        "dashboard_digest",
        "datasource_health",
    }:
        parts.append(f"live_error: {metrics['live_error']}")
    health_rows = metrics.get("datasource_health") or []
    if health_rows:
        parts.append("datasource health (from Grafana API; do not Shell-curl this):")
        for h in health_rows[:6]:
            if not isinstance(h, dict):
                continue
            uid = h.get("uid") or "?"
            st = h.get("status") or "?"
            code = h.get("http_status")
            msg = str(h.get("message") or "")[:160]
            ok = "ok" if h.get("ok") else "fail"
            parts.append(
                f"- {uid}: {ok} status={st}"
                + (f" http={code}" if code is not None else "")
                + (f" — {msg}" if msg else "")
            )
            if h.get("endpoint"):
                parts.append(f"  endpoint: {h['endpoint']}")
    ds_list = metrics.get("datasources") or []
    if ds_list:
        parts.append("datasources:")
        for d in ds_list[:8]:
            if not isinstance(d, dict):
                continue
            parts.append(
                f"- {d.get('name') or '?'} uid={d.get('uid') or '?'} "
                f"type={d.get('type') or '?'} url={d.get('url') or '?'}"
            )
    digests = metrics.get("dashboards") or []
    if digests:
        parts.append("known dashboards:")
        for d in digests[:8]:
            if not isinstance(d, dict):
                continue
            title = d.get("title") or "dashboard"
            uid = d.get("uid")
            url = d.get("url")
            line = f"- {title}"
            if uid:
                line += f" uid={uid}"
            if url:
                line += f" ({url})"
            parts.append(line)
    panel_queries = metrics.get("panel_queries") or []
    if panel_queries:
        parts.append("dashboard panels:")
        for p in panel_queries[:16]:
            if not isinstance(p, dict):
                continue
            dash = p.get("dashboard_title") or p.get("dashboard_uid") or "?"
            title = p.get("title") or "panel"
            expr = str(p.get("expr") or "")[:140]
            uid = p.get("dashboard_uid")
            uid_s = f" uid={uid}" if uid else ""
            parts.append(f"- [{dash}{uid_s}] {title}: `{expr}`" if expr else f"- [{dash}{uid_s}] {title}")
    matched = metrics.get("matched_panels") or []
    if matched:
        parts.append("matched dashboard panels (exprs run when present in series above):")
        for p in matched[:4]:
            if not isinstance(p, dict):
                continue
            parts.append(
                f"- {p.get('title') or 'panel'}: `{str(p.get('expr') or '')[:160]}`"
            )

    live = metrics.get("live_metrics") or []
    if live:
        parts.append("series (ranked by last; highest first):")
        for item in live[:6]:
            if not isinstance(item, dict):
                parts.append(f"- {item}")
                continue
            label = item.get("label") or "metric"
            if item.get("error"):
                parts.append(f"- {label}: error={item['error']}")
                continue
            last = item.get("last")
            series = item.get("series") or []
            last_s = f"{last}" if last is not None else "n/a"
            count = item.get("series_count")
            count_s = f" (series={count})" if count is not None else ""
            parts.append(f"- {label}: last={last_s}{count_s}")
            for s in series[:6]:
                if not isinstance(s, dict):
                    continue
                raw = s.get("metric") or {}
                if not isinstance(raw, dict):
                    raw = {}
                route = (
                    raw.get("handler")
                    or raw.get("path")
                    or raw.get("route")
                    or raw.get("uri")
                    or raw.get("endpoint")
                )
                dim = route or (
                    ",".join(f"{k}={raw[k]}" for k in list(raw)[:3]) if raw else "series"
                )
                parts.append(f"    • {dim}: last={s.get('last')}")
    elif metrics.get("live_error") or status in {"empty", "error"}:
        parts.append(
            "series: none with finite values. Call query_metrics / mcp__prism__metrics "
            "once with the user's question — do not Shell-curl Prometheus."
        )

    alerts = metrics.get("alerts") or []
    if alerts:
        parts.append("alerts:")
        for alert in alerts[:5]:
            if isinstance(alert, dict):
                title = (
                    alert.get("title")
                    or alert.get("name")
                    or alert.get("key")
                    or "alert"
                )
                state = alert.get("status") or alert.get("state") or ""
                state_s = f" [{state}]" if state else ""
                parts.append(f"- {title}{state_s}")
            else:
                parts.append(f"- {alert}")

    parts.append(
        "Caveat: rate/ratio probes are not lifetime totals. Windowed "
        "`increase`/`sum` counts are approximate over the query range. "
        "A per-handler exact count is only valid when a path-filtered series "
        "is present above; otherwise say the global aggregate is what Prism "
        "returned and that handler-scoped labels were not available."
    )
    if metrics.get("note"):
        parts.append(f"note: {metrics['note']}")
    return "\n".join(parts)
