from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from datetime import UTC, datetime
from typing import Any

from app.core.enums import WorkEntityType
from app.work.adapters.base import NormalizedWorkEntity
from app.work.adapters.elasticsearch.normalizer import ElasticsearchNormalizer

_DIGEST_CAP = 50
_FILE_FRAME_RE = re.compile(
    r"([\w./\\-]+\.(?:py|ts|tsx|js|jsx|go|rs|java|rb|php|cs|kt))\b",
    re.IGNORECASE,
)


def signature_hash(*, service: str, exception_type: str, fingerprint: str) -> str:
    material = f"{service.strip().lower()}|{exception_type.strip()}|{fingerprint.strip()}"
    digest = hashlib.sha256(material.encode("utf-8")).hexdigest()[:24]
    return f"es:sig:{digest}"


def _message_fingerprint(message: str) -> str:
    # Collapse digits/UUIDs so the same error shape clusters together.
    text = re.sub(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", "<uuid>", message, flags=re.I)
    text = re.sub(r"\b\d+\b", "N", text)
    text = re.sub(r"\s+", " ", text).strip().lower()
    return text[:200]


def _top_frame(stack: str | None) -> str:
    if not stack:
        return ""
    match = _FILE_FRAME_RE.search(stack)
    return match.group(1).replace("\\", "/") if match else ""


def signature_key_from_entity(entity: NormalizedWorkEntity) -> str:
    meta = entity.metadata_json or {}
    service = str(meta.get("service") or "unknown")
    exception = str(meta.get("exception_type") or "")
    stack = str(meta.get("stack_preview") or "")
    message = str(meta.get("message") or entity.title or "")
    fingerprint = _top_frame(stack) or _message_fingerprint(message)
    return signature_hash(service=service, exception_type=exception or "Error", fingerprint=fingerprint)


def cluster_hits_to_digests(
    entities: list[NormalizedWorkEntity],
    *,
    index_pattern: str,
    cap: int = _DIGEST_CAP,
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
        title = newest.title or f"Error in {service}"
        stack = str(meta.get("stack_preview") or "")
        message = str(meta.get("message") or "")
        top_file = _top_frame(stack)

        body_lines = [
            f"Count: {len(group)}",
            f"First seen: {first_seen.isoformat()}",
            f"Last seen: {last_seen.isoformat()}",
            f"Service: {service}",
        ]
        if exception:
            body_lines.append(f"Exception: {exception}")
        if top_file:
            body_lines.append(f"Top file: {top_file}")
        if message:
            body_lines.append(f"Sample: {message[:800]}")
        if stack:
            body_lines.append(f"Stack:\n{stack[:2000]}")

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
                    "sample_ids": sample_ids,
                    "index_pattern": index_pattern,
                    "top_file": top_file or None,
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
    return digests[:cap]


def digests_from_raw_hits(
    hits: list[dict[str, Any]],
    *,
    field_map: dict[str, Any] | None,
    index_pattern: str,
    kibana_url: str | None = None,
    cap: int = _DIGEST_CAP,
) -> list[NormalizedWorkEntity]:
    normalizer = ElasticsearchNormalizer()
    entities = [
        normalizer.normalize_hit(hit, field_map=field_map, kibana_url=kibana_url)
        for hit in hits
        if isinstance(hit, dict)
    ]
    return cluster_hits_to_digests(entities, index_pattern=index_pattern, cap=cap)
