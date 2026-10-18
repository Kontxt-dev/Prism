"""Force-seed Prism code hits from log stack frames / top_file metadata.

Live ES/Splunk hits ground the incident; this module turns those frames into
indexed code evidence so the pack can cite real files instead of hoping the
parallel code search lucks into the same paths.

Stack-less fallback: route_map exact hits > logger modules + service_map paths.
Exception types boost the search query when stacks are missing.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from app.work.adapters.log_stack import extract_stack_from_text, top_frame
from app.work.linker.explicit import ExplicitLinker
from app.work.observability.stackless import (
    logger_to_path_hint,
    path_hints_from_cards,
    path_hints_for_services,
)

SEED_CHANNEL = "log_stack_seed"
_MAX_PATHS = 5
_MAX_HITS = 12
_MIN_SEED_SCORE = 0.88
_ROUTE_SEED_BONUS = 0.05
_STACK_SEED_BONUS = 0.08


def extract_exception_types(hits: list[dict[str, Any]], *, limit: int = 3) -> list[str]:
    """Collect exception type names for query boost (TimeoutError, etc.)."""
    out: list[str] = []
    seen: set[str] = set()
    for hit in hits:
        if not isinstance(hit, dict):
            continue
        meta = hit.get("metadata") if isinstance(hit.get("metadata"), dict) else {}
        raw = meta.get("exception_type") or hit.get("exception_type")
        if not raw:
            continue
        name = str(raw).strip().split()[0].strip("[]():,.")
        # Prefer simple class name: package.TimeoutError → TimeoutError
        if "." in name:
            name = name.rsplit(".", 1)[-1]
        low = name.lower()
        if len(name) < 3 or low in seen:
            continue
        if not any(c.isalpha() for c in name):
            continue
        seen.add(low)
        out.append(name)
        if len(out) >= limit:
            break
    return out


def extract_paths_from_log_hits(
    hits: list[dict[str, Any]],
    *,
    extra_path_hints: list[str] | None = None,
    service_map: dict[str, Any] | None = None,
) -> list[str]:
    """Collect unique file paths — stack/route_map first, soft hints last."""
    linker = ExplicitLinker()
    stack_paths: list[str] = []
    route_paths: list[str] = []
    soft_paths: list[str] = []
    seen: set[str] = set()

    def _add(bucket: list[str], raw: str | None) -> None:
        path = (raw or "").replace("\\", "/").lstrip("./").strip()
        if not path or path in seen:
            return
        if path.startswith("elasticsearch-") or path.startswith("splunk-"):
            return
        if "/" not in path and "." not in path:
            return
        seen.add(path)
        bucket.append(path)

    services: list[str] = []
    routes: list[str] = []

    for hit in hits:
        if not isinstance(hit, dict):
            continue
        meta = hit.get("metadata") if isinstance(hit.get("metadata"), dict) else {}
        _add(stack_paths, meta.get("top_file") if meta else None)
        _add(stack_paths, hit.get("top_file"))

        stack = ""
        if meta:
            stack = str(meta.get("stack_preview") or "")
        if not stack:
            body = str(
                hit.get("chunk_text") or hit.get("body_snippet") or hit.get("message") or ""
            )
            stack = extract_stack_from_text(body) or ""
        frame = top_frame(stack)
        _add(stack_paths, frame)

        svc = (meta.get("service") if meta else None) or hit.get("service")
        if svc and str(svc) not in services:
            services.append(str(svc))
        route = (meta.get("route") if meta else None) or hit.get("route")
        if route and str(route) not in routes:
            routes.append(str(route))

        logger = None
        if meta:
            logger = meta.get("logger") or meta.get("logger_name")
        logger = logger or hit.get("logger")
        if logger:
            _add(soft_paths, logger_to_path_hint(str(logger)))

        blob = " ".join(
            str(p)
            for p in (
                hit.get("qualified_name"),
                hit.get("title"),
                hit.get("summary"),
                hit.get("chunk_text"),
                hit.get("body_snippet"),
                hit.get("message"),
                stack,
            )
            if p
        )
        for path in linker.extract_file_paths(blob):
            _add(stack_paths, path)

    # Exact route_map hits before broad service default_paths.
    if service_map and (services or routes):
        for p in path_hints_for_services(
            service_map, services=services, routes=routes
        ):
            # route_map values tend to be concrete files; default_paths are dirs.
            has_ext = "." in p.rsplit("/", 1)[-1]
            _add(route_paths if has_ext or routes else soft_paths, p)

    for hint in path_hints_from_cards(
        [
            {
                "service": (h.get("metadata") or {}).get("service")
                if isinstance(h.get("metadata"), dict)
                else h.get("service"),
                "route": (h.get("metadata") or {}).get("route")
                if isinstance(h.get("metadata"), dict)
                else h.get("route"),
                "logger": (h.get("metadata") or {}).get("logger")
                if isinstance(h.get("metadata"), dict)
                else h.get("logger"),
                "top_file": (h.get("metadata") or {}).get("top_file")
                if isinstance(h.get("metadata"), dict)
                else h.get("top_file"),
                "stack_preview": (h.get("metadata") or {}).get("stack_preview")
                if isinstance(h.get("metadata"), dict)
                else None,
            }
            for h in hits
            if isinstance(h, dict)
        ],
        service_map=service_map,
    ):
        _add(soft_paths, hint)

    for hint in extra_path_hints or []:
        _add(soft_paths, hint)

    ordered = stack_paths + route_paths + soft_paths

    def _path_rank(p: str) -> tuple[int, int, str]:
        has_ext = 1 if "." in p.rsplit("/", 1)[-1] else 0
        depth = p.count("/")
        return (-has_ext, -depth, p)

    # Keep tier order, sort within each tier.
    tiers = [stack_paths, route_paths, soft_paths]
    out: list[str] = []
    for tier in tiers:
        for p in sorted(tier, key=_path_rank):
            if p not in out:
                out.append(p)
    return out if out else sorted(ordered, key=_path_rank)


def seed_code_hits_from_logs(
    project_id: UUID | str,
    log_hits: list[dict[str, Any]],
    *,
    intelligence_repo: Any | None = None,
    max_paths: int = _MAX_PATHS,
    max_hits: int = _MAX_HITS,
    extra_path_hints: list[str] | None = None,
    service_map: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Resolve log stack / stack-less path hints against the code index."""
    paths = extract_paths_from_log_hits(
        log_hits,
        extra_path_hints=extra_path_hints,
        service_map=service_map,
    )[: max(1, max_paths)]
    exceptions = extract_exception_types(log_hits)
    trace: dict[str, Any] = {
        "paths_extracted": list(paths),
        "paths_resolved": [],
        "hits_added": 0,
        "stackless_hints": bool(extra_path_hints or service_map),
        "exception_phrases": list(exceptions),
        "route_map_priority": True,
    }
    if not paths and not exceptions:
        return [], trace

    repo = intelligence_repo
    if repo is None:
        from app.intelligence.dependencies import get_intelligence_repository

        repo = get_intelligence_repository()

    pid = str(project_id)
    query_parts = list(paths) + exceptions
    rows = repo.search_paths(
        pid,
        query=" ".join(query_parts) if query_parts else " ",
        path_hints=paths or None,
        limit=max_hits,
    )
    if not rows:
        return [], trace

    # Paths that came from stacks / route_map get a score bonus.
    stack_set = set(
        extract_paths_from_log_hits(log_hits, service_map=None)[:max_paths]
    )
    route_set: set[str] = set()
    if service_map:
        svcs, routes = [], []
        for hit in log_hits:
            if not isinstance(hit, dict):
                continue
            meta = hit.get("metadata") if isinstance(hit.get("metadata"), dict) else {}
            svc = meta.get("service") or hit.get("service")
            route = meta.get("route") or hit.get("route")
            if svc:
                svcs.append(str(svc))
            if route:
                routes.append(str(route))
        route_set = set(
            path_hints_for_services(service_map, services=svcs, routes=routes)
        )

    resolved: list[str] = []
    hits: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        path = str(row.get("file_path") or "").replace("\\", "/")
        if path and path not in resolved:
            resolved.append(path)
        key = str(row.get("symbol_id") or f"{path}:{row.get('start_line')}")
        if key in seen_keys:
            continue
        seen_keys.add(key)
        bonus = 0.0
        if path in stack_set or any(path.endswith(s) or s.endswith(path) for s in stack_set):
            bonus += _STACK_SEED_BONUS
        if path in route_set or any(path.endswith(r) or r.endswith(path) for r in route_set):
            bonus += _ROUTE_SEED_BONUS
        # Exception name in symbol/qualified_name → slight boost.
        qn = str(row.get("qualified_name") or row.get("name") or "")
        if exceptions and any(ex in qn for ex in exceptions):
            bonus += 0.03
        hits.append(_row_to_seed_hit(row, score_bonus=bonus))
        if len(hits) >= max_hits:
            break

    # Prefer higher-scored seeds first.
    hits.sort(key=lambda h: float(h.get("score") or 0), reverse=True)
    trace["paths_resolved"] = resolved
    trace["hits_added"] = len(hits)
    return hits, trace


def _row_to_seed_hit(row: dict[str, Any], *, score_bonus: float = 0.0) -> dict[str, Any]:
    path = row.get("file_path")
    sid = row.get("symbol_id")
    score = max(
        _MIN_SEED_SCORE,
        float(row.get("score") or _MIN_SEED_SCORE) + score_bonus,
    )
    channels = set(row.get("match_channels") or [])
    channels.add(SEED_CHANNEL)
    channel_scores = dict(row.get("channel_scores") or {})
    channel_scores[SEED_CHANNEL] = score
    return {
        "symbol_id": sid,
        "hit_id": f"log_seed:{sid or path}",
        "name": row.get("name"),
        "kind": row.get("kind") or "symbol",
        "qualified_name": row.get("qualified_name"),
        "file_path": path,
        "start_line": row.get("start_line"),
        "end_line": row.get("end_line"),
        "signature": row.get("signature"),
        "summary": row.get("summary"),
        "score": score,
        "source": SEED_CHANNEL,
        "match_channels": sorted(channels),
        "channel_scores": channel_scores,
        "chunk_id": row.get("chunk_id"),
        "chunk_text": row.get("chunk_text") or row.get("body_snippet"),
        "body_snippet": row.get("body_snippet"),
        "chunk_start_line": row.get("chunk_start_line") or row.get("start_line"),
        "chunk_end_line": row.get("chunk_end_line") or row.get("end_line"),
        "evidence_id": row.get("evidence_id"),
        "evidence_json": row.get("evidence_json"),
    }
