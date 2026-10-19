from __future__ import annotations

import hashlib
import re
from collections import Counter, defaultdict
from datetime import UTC, datetime
from typing import Any

from app.core.enums import WorkEntityType
from app.work.adapters.base import NormalizedWorkEntity
from app.work.adapters.elasticsearch.normalizer import ElasticsearchNormalizer
from app.work.adapters.log_stack import (
    STACK_BODY_CHARS,
    STACK_PREVIEW_CHARS,
    best_stack_preview,
    extract_stack_from_text,
    top_frame,
)

# Keep in sync with live_policy.DIGEST_STORE_CAP.
DIGEST_CAP = 40


def signature_hash(
    *, service: str, exception_type: str, fingerprint: str, ops: str = ""
) -> str:
    material = (
        f"{service.strip().lower()}|{exception_type.strip()}|"
        f"{fingerprint.strip()}|{ops.strip()}"
    )
    digest = hashlib.sha256(material.encode("utf-8")).hexdigest()[:24]
    return f"es:sig:{digest}"


def _message_fingerprint(message: str) -> str:
    from app.work.observability.stackless import message_fingerprint

    return message_fingerprint(message)


def signature_key_from_entity(entity: NormalizedWorkEntity) -> str:
    from app.work.observability.error_digest import (
        enrich_entity_http_ops,
        signature_ops_material,
    )

    enrich_entity_http_ops(entity)
    meta = entity.metadata_json or {}
    service = str(meta.get("service") or "unknown")
    exception = str(meta.get("exception_type") or "")
    stack = str(meta.get("stack_preview") or "")
    message = str(meta.get("message") or entity.title or "")
    if not stack:
        stack = extract_stack_from_text(message)
    # Prefer message shape so hits with/without stack still cluster; stack
    # richness is chosen later via best_stack_preview within the bucket.
    fingerprint = (
        _message_fingerprint(message)
        or top_frame(stack)
        or str(meta.get("top_file") or "")
        or "unknown"
    )
    return signature_hash(
        service=service,
        exception_type=exception or "Error",
        fingerprint=fingerprint,
        ops=signature_ops_material(meta),
    )


def _distinct_messages(group: list[NormalizedWorkEntity], *, limit: int = 3) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for entity in group:
        msg = str((entity.metadata_json or {}).get("message") or entity.title or "").strip()
        if not msg:
            continue
        key = _message_fingerprint(msg)
        if key in seen:
            continue
        seen.add(key)
        out.append(msg[:400])
        if len(out) >= limit:
            break
    return out


def _level_summary(group: list[NormalizedWorkEntity]) -> str:
    counts: Counter[str] = Counter()
    for entity in group:
        level = str((entity.metadata_json or {}).get("level") or entity.status or "unknown")
        counts[level.lower()] += 1
    if not counts:
        return ""
    return ", ".join(f"{name}={n}" for name, n in counts.most_common(5))


def cluster_hits_to_digests(
    entities: list[NormalizedWorkEntity],
    *,
    index_pattern: str,
    cap: int = DIGEST_CAP,
) -> list[NormalizedWorkEntity]:
    """Collapse live/error hits into at most `cap` signature digests."""
    buckets: dict[str, list[NormalizedWorkEntity]] = defaultdict(list)
    for entity in entities:
        buckets[signature_key_from_entity(entity)].append(entity)

    digests: list[NormalizedWorkEntity] = []
    for sig_id, group in buckets.items():
        group_sorted = sorted(
            group,
            key=lambda e: e.source_updated_at or datetime.min.replace(tzinfo=UTC),
            reverse=True,
        )
        newest = group_sorted[0]
        oldest = group_sorted[-1]
        meta = newest.metadata_json or {}
        sample_ids = [
            (e.metadata_json or {}).get("doc_id")
            for e in group_sorted[:5]
            if (e.metadata_json or {}).get("doc_id")
        ]
        first_seen = oldest.source_updated_at or datetime.now(UTC)
        last_seen = newest.source_updated_at or datetime.now(UTC)
        service = str(meta.get("service") or "unknown")
        exception = str(meta.get("exception_type") or "")
        level = str(meta.get("level") or newest.status or "unknown")
        http_method = str(meta.get("http_method") or "") or None
        route = str(meta.get("route") or "") or None
        status_code = meta.get("status_code")
        title = newest.title or f"Error in {service}"
        if http_method and route and http_method not in (title or ""):
            title = f"{http_method} {route} — {title}"
        message = str(meta.get("message") or "")
        # Prefer the richest stack in the cluster, not only the newest hit.
        stack = best_stack_preview(group_sorted)
        top_file = top_frame(stack) or str(meta.get("top_file") or "")
        samples = _distinct_messages(group_sorted)
        levels = _level_summary(group_sorted)

        # Dense, FTS-friendly body — used when live EventResolver falls back to cache.
        body_lines = [
            "Error signature digest",
            "Provider: elasticsearch",
            f"Index: {index_pattern}",
            f"Count: {len(group)}",
            f"First seen: {first_seen.isoformat()}",
            f"Last seen: {last_seen.isoformat()}",
            f"Service: {service}",
            f"Level: {level}",
        ]
        if http_method:
            body_lines.append(f"HTTP method: {http_method}")
        if route:
            body_lines.append(f"Route: {route}")
        if status_code:
            body_lines.append(f"Status: {status_code}")
        if levels:
            body_lines.append(f"Levels: {levels}")
        if exception:
            body_lines.append(f"Exception: {exception}")
        if top_file:
            body_lines.append(f"Top file: {top_file}")
        if samples:
            for i, sample in enumerate(samples, start=1):
                body_lines.append(f"Sample {i}: {sample}")
        elif message:
            body_lines.append(f"Sample: {message[:800]}")
        if stack:
            body_lines.append(f"Stack:\n{stack[:STACK_BODY_CHARS]}")

        digests.append(
            NormalizedWorkEntity(
                entity_type=WorkEntityType.LOG.value,
                provider="elasticsearch",
                external_id=sig_id,
                title=title[:500],
                body_raw="\n".join(body_lines),
                status="active",
                external_url=newest.external_url,
                metadata_json={
                    "count": len(group),
                    "first_seen": first_seen.isoformat(),
                    "last_seen": last_seen.isoformat(),
                    "service": service,
                    "exception_type": exception or None,
                    "level": level,
                    "levels": levels or None,
                    "sample_ids": sample_ids,
                    "sample_messages": samples,
                    "index_pattern": index_pattern,
                    "top_file": top_file or None,
                    "stack_preview": stack[:STACK_PREVIEW_CHARS] if stack else None,
                    "http_method": http_method,
                    "route": route,
                    "status_code": str(status_code) if status_code is not None else None,
                    "is_signature_digest": True,
                },
                source_updated_at=last_seen,
            )
        )

    digests.sort(
        key=lambda d: (
            int((d.metadata_json or {}).get("count") or 0),
            d.source_updated_at or datetime.min.replace(tzinfo=UTC),
        ),
        reverse=True,
    )
    from app.work.observability.error_digest import select_digests_for_store

    return select_digests_for_store(digests, cap=cap)


def digests_from_raw_hits(
    hits: list[dict[str, Any]],
    *,
    field_map: dict[str, Any] | None,
    index_pattern: str,
    kibana_url: str | None = None,
    cap: int = DIGEST_CAP,
) -> list[NormalizedWorkEntity]:
    from app.work.recall.log_events import is_persistable_log_entity

    normalizer = ElasticsearchNormalizer()
    entities = [
        normalizer.normalize_hit(hit, field_map=field_map, kibana_url=kibana_url)
        for hit in hits
        if isinstance(hit, dict)
    ]
    entities = [e for e in entities if is_persistable_log_entity(e)]
    return cluster_hits_to_digests(entities, index_pattern=index_pattern, cap=cap)
