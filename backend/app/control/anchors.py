"""ARB-style + placement anchor expansions — tests, config, webhooks, packages."""

from __future__ import annotations

import asyncio
import re
from typing import Any

from app.intelligence.iterative_retrieval import merge_iterative_hits

_PLACEMENT_RE = re.compile(
    r"\b(webhook|httpx|outbound|slack|pagerduty|alert|notify|notification|"
    r"integration|events?|pubsub|callback|hook)\b",
    re.I,
)


def _tag(hit: dict[str, Any], channel: str) -> dict[str, Any]:
    out = dict(hit)
    channels = set(out.get("match_channels") or [])
    channels.add(channel)
    out["match_channels"] = sorted(channels)
    return out


def placement_expansion_queries(query: str) -> list[tuple[str, str]]:
    """Placement anchors for greenfield outbound/integration features."""
    q = (query or "").strip()
    if not q:
        return []
    out: list[tuple[str, str]] = [
        ("anchor_placement_webhook", f"{q} webhook httpx outbound request"),
        ("anchor_placement_notify", f"{q} notify slack pagerduty alert notification"),
        ("anchor_placement_pkg", f"{q} packages services integration client"),
        ("anchor_placement_http", f"{q} http client aiohttp requests post"),
    ]
    if _PLACEMENT_RE.search(q):
        out.append(("anchor_placement_event", f"{q} event handler subscriber publish"))
    # Dedupe
    seen: set[str] = set()
    deduped: list[tuple[str, str]] = []
    for label, sq in out:
        key = sq.lower()
        if key in seen:
            continue
        seen.add(key)
        deduped.append((label, sq))
    return deduped


def anchor_expansion_queries(query: str, seed_paths: list[str]) -> list[tuple[str, str]]:
    """
    Return (label, search_query) pairs for ARB-style + placement expansions.
    """
    q = (query or "").strip()
    out: list[tuple[str, str]] = []
    if not q:
        return out
    out.append(("anchor_test", f"{q} test pytest unittest"))
    out.append(("anchor_config", f"{q} config settings"))
    out.append(("anchor_entry", f"{q} router handler endpoint api"))
    out.append(("anchor_similar", f"{q} similar feature implementation"))
    out.extend(placement_expansion_queries(q))
    for fp in seed_paths[:3]:
        base = fp.rsplit("/", 1)[-1]
        stem = base.rsplit(".", 1)[0]
        if stem and not stem.startswith("test"):
            out.append(("anchor_test", f"test_{stem} {stem}_test"))
    seen: set[str] = set()
    deduped: list[tuple[str, str]] = []
    for label, sq in out:
        key = sq.lower()
        if key in seen:
            continue
        seen.add(key)
        deduped.append((label, sq))
    return deduped[:10]


async def expand_anchor_hits(
    *,
    query_service: Any,
    project_id: Any,
    query: str,
    seed_hits: list[dict[str, Any]],
    limit: int = 8,
    disabled_channels: set[str] | None = None,
    max_expansions: int = 6,
    force_graph: bool = True,
    force_map: bool = True,
    time_budget_sec: float = 2.5,
) -> list[dict[str, Any]]:
    """Run targeted searches in parallel under a time budget and merge into seed hits."""
    seed_paths = [
        str(h.get("file_path"))
        for h in seed_hits
        if isinstance(h, dict) and h.get("file_path")
    ]
    expansions = anchor_expansion_queries(query, seed_paths)[:max_expansions]

    async def _one(label: str, sq: str) -> list[dict[str, Any]]:
        more = await query_service.search(
            project_id,
            sq,
            limit=max(4, limit // 2),
            mode="hybrid",
            disabled_channels=disabled_channels,
            force_graph=force_graph,
            force_map=force_map,
        )
        return [_tag(hit, label) for hit in more]

    secondary: list[dict[str, Any]] = []
    try:
        results = await asyncio.wait_for(
            asyncio.gather(
                *[_one(label, sq) for label, sq in expansions],
                return_exceptions=True,
            ),
            timeout=time_budget_sec,
        )
        for r in results:
            if isinstance(r, Exception):
                continue
            secondary.extend(r)
    except asyncio.TimeoutError:
        # Partial: run sequential first 2 if gather timed out entirely
        for label, sq in expansions[:2]:
            try:
                secondary.extend(await _one(label, sq))
            except Exception:  # noqa: BLE001
                break

    if not secondary:
        return seed_hits
    return merge_iterative_hits(
        seed_hits,
        secondary,
        limit=max(limit * 4, 48),
        secondary_boost=1.02,
    )


def ensure_anchor_pack_slots(pack: dict[str, Any]) -> dict[str, Any]:
    """
    Prefer at least one test-like, entrypoint-like, and placement-like path in primary.
    """
    if not pack:
        return pack
    out = dict(pack)
    primary = list(out.get("primary_evidence") or [])
    related = list(out.get("related_evidence") or [])
    definitions = list(out.get("definitions") or [])
    pool = primary + related + definitions

    def _is_test(item: dict[str, Any]) -> bool:
        fp = str(item.get("file_path") or "").lower()
        return "test" in fp or fp.endswith("_test.py") or "/tests/" in fp

    def _is_entry(item: dict[str, Any]) -> bool:
        fp = str(item.get("file_path") or "").lower()
        qn = str(item.get("qualified_name") or "").lower()
        return any(
            x in fp or x in qn
            for x in ("router", "route", "handler", "endpoint", "main", "api")
        )

    def _is_placement(item: dict[str, Any]) -> bool:
        fp = str(item.get("file_path") or "").lower()
        qn = str(item.get("qualified_name") or "").lower()
        blob = fp + " " + qn
        return bool(
            re.search(
                r"webhook|httpx|outbound|slack|pager|notify|alert|integration",
                blob,
                re.I,
            )
        )

    has_test = any(_is_test(p) for p in primary if isinstance(p, dict))
    has_entry = any(_is_entry(p) for p in primary if isinstance(p, dict))
    has_place = any(_is_placement(p) for p in primary if isinstance(p, dict))
    forced = 0
    if not has_test:
        for item in pool:
            if isinstance(item, dict) and _is_test(item) and item not in primary:
                primary.append(item)
                forced += 1
                break
    if not has_entry:
        for item in pool:
            if isinstance(item, dict) and _is_entry(item) and item not in primary:
                primary.append(item)
                forced += 1
                break
    if not has_place:
        for item in pool:
            if isinstance(item, dict) and _is_placement(item) and item not in primary:
                primary.append(item)
                forced += 1
                break
    out["primary_evidence"] = primary
    cov = dict(out.get("coverage") or {})
    cov["forced_anchor_slots"] = forced
    out["coverage"] = cov
    return out
