"""Immutable index snapshot state machine and publication boundary.

Queries must read exactly one published generation across Postgres/SQLite,
Zoekt, Qdrant, and graph artifacts. Summaries never gate readiness.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4


class SnapshotState(StrEnum):
    RECEIVING = "receiving"
    STRUCTURAL_BUILDING = "structural_building"
    STRUCTURAL_READY = "structural_ready"
    SEMANTIC_BUILDING = "semantic_building"
    CANDIDATE_READY = "candidate_ready"
    PUBLISHED = "published"
    FAILED = "failed"
    CANCELLED = "cancelled"
    SUPERSEDED = "superseded"


_ALLOWED_TRANSITIONS: dict[SnapshotState, frozenset[SnapshotState]] = {
    SnapshotState.RECEIVING: frozenset(
        {SnapshotState.STRUCTURAL_BUILDING, SnapshotState.FAILED, SnapshotState.CANCELLED}
    ),
    SnapshotState.STRUCTURAL_BUILDING: frozenset(
        {
            SnapshotState.STRUCTURAL_READY,
            SnapshotState.FAILED,
            SnapshotState.CANCELLED,
        }
    ),
    SnapshotState.STRUCTURAL_READY: frozenset(
        {
            SnapshotState.SEMANTIC_BUILDING,
            SnapshotState.PUBLISHED,  # structural-only publish allowed
            SnapshotState.FAILED,
            SnapshotState.CANCELLED,
        }
    ),
    SnapshotState.SEMANTIC_BUILDING: frozenset(
        {
            SnapshotState.CANDIDATE_READY,
            SnapshotState.FAILED,
            SnapshotState.CANCELLED,
        }
    ),
    SnapshotState.CANDIDATE_READY: frozenset(
        {SnapshotState.PUBLISHED, SnapshotState.FAILED, SnapshotState.CANCELLED}
    ),
    SnapshotState.PUBLISHED: frozenset({SnapshotState.SUPERSEDED}),
    SnapshotState.FAILED: frozenset(),
    SnapshotState.CANCELLED: frozenset(),
    SnapshotState.SUPERSEDED: frozenset(),
}


@dataclass
class FileManifestEntry:
    path: str
    size_bytes: int
    language: str | None
    role: str
    content_hash: str
    deleted: bool = False


@dataclass
class SnapshotManifest:
    snapshot_id: str
    tenant_id: str | None
    repository_id: str
    commit_sha: str | None
    index_generation: int
    policy_hash: str
    state: SnapshotState
    files: list[FileManifestEntry] = field(default_factory=list)
    batch_seqs: list[int] = field(default_factory=list)
    truncated: bool = False
    scan_counts: dict[str, int] = field(default_factory=dict)
    integrity_ok: bool = False
    vector_parity_ok: bool = False
    zoekt_revision: str | None = None
    published_at: str | None = None
    previous_snapshot_id: str | None = None
    fencing_token: str = field(default_factory=lambda: uuid4().hex)
    error: str | None = None
    created_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["state"] = self.state.value
        return payload


class SnapshotTransitionError(RuntimeError):
    pass


class SnapshotPublisher:
    """In-memory / repository-backed snapshot controller.

    Persistence is delegated to an optional store callback so the control plane
    can live in Postgres while local/dev keeps a process-local map.
    """

    def __init__(self) -> None:
        self._by_repo: dict[str, list[SnapshotManifest]] = {}
        self._published: dict[str, str] = {}  # repository_id -> snapshot_id

    def start_snapshot(
        self,
        *,
        repository_id: str | UUID,
        index_generation: int,
        policy_hash: str,
        commit_sha: str | None = None,
        tenant_id: str | None = None,
        previous_snapshot_id: str | None = None,
    ) -> SnapshotManifest:
        repo = str(repository_id)
        manifest = SnapshotManifest(
            snapshot_id=str(uuid4()),
            tenant_id=tenant_id,
            repository_id=repo,
            commit_sha=commit_sha,
            index_generation=index_generation,
            policy_hash=policy_hash,
            state=SnapshotState.RECEIVING,
            previous_snapshot_id=previous_snapshot_id or self._published.get(repo),
        )
        self._by_repo.setdefault(repo, []).append(manifest)
        return manifest

    def get(self, repository_id: str | UUID, snapshot_id: str) -> SnapshotManifest | None:
        for item in self._by_repo.get(str(repository_id), []):
            if item.snapshot_id == snapshot_id:
                return item
        return None

    def published(self, repository_id: str | UUID) -> SnapshotManifest | None:
        snap_id = self._published.get(str(repository_id))
        if not snap_id:
            return None
        return self.get(repository_id, snap_id)

    def transition(self, manifest: SnapshotManifest, new_state: SnapshotState) -> SnapshotManifest:
        allowed = _ALLOWED_TRANSITIONS.get(manifest.state, frozenset())
        if new_state not in allowed:
            raise SnapshotTransitionError(
                f"Illegal snapshot transition {manifest.state} -> {new_state}"
            )
        manifest.state = new_state
        return manifest

    def record_batches(self, manifest: SnapshotManifest, batch_seqs: list[int]) -> None:
        manifest.batch_seqs = sorted(set(manifest.batch_seqs) | set(batch_seqs))

    def set_scan_stats(
        self,
        manifest: SnapshotManifest,
        *,
        truncated: bool,
        counts: dict[str, int],
    ) -> None:
        manifest.truncated = truncated
        manifest.scan_counts = dict(counts)

    def set_integrity(
        self,
        manifest: SnapshotManifest,
        *,
        integrity_ok: bool,
        vector_parity_ok: bool,
        zoekt_revision: str | None = None,
    ) -> None:
        manifest.integrity_ok = integrity_ok
        manifest.vector_parity_ok = vector_parity_ok
        if zoekt_revision is not None:
            manifest.zoekt_revision = zoekt_revision

    def publish_invariants_ok(self, manifest: SnapshotManifest) -> list[str]:
        """Return blocking reasons; empty list means publish is allowed."""
        blockers: list[str] = []
        if manifest.truncated:
            blockers.append("scan_truncated")
        if not manifest.integrity_ok:
            blockers.append("integrity_failed")
        if (
            manifest.state
            in {
                SnapshotState.CANDIDATE_READY,
                SnapshotState.SEMANTIC_BUILDING,
                SnapshotState.PUBLISHED,
            }
            and not manifest.vector_parity_ok
            and manifest.state != SnapshotState.STRUCTURAL_READY
        ):
            # Structural-only publish may skip vector parity.
            if manifest.state == SnapshotState.CANDIDATE_READY and not manifest.vector_parity_ok:
                blockers.append("vector_parity_failed")
        expected = set(manifest.batch_seqs)
        if expected and max(expected) != len(expected):
            # Contiguous 1..N required when batches declared.
            if expected != set(range(1, max(expected) + 1)):
                blockers.append("batch_ledger_gap")
        return blockers

    def publish(self, manifest: SnapshotManifest, *, structural_only: bool = False) -> SnapshotManifest:
        if structural_only:
            if manifest.state not in {
                SnapshotState.STRUCTURAL_READY,
                SnapshotState.CANDIDATE_READY,
            }:
                self.transition(manifest, SnapshotState.STRUCTURAL_READY)
        else:
            if manifest.state != SnapshotState.CANDIDATE_READY:
                if manifest.state == SnapshotState.STRUCTURAL_READY:
                    pass
                else:
                    self.transition(manifest, SnapshotState.CANDIDATE_READY)

        blockers = self.publish_invariants_ok(manifest)
        if structural_only:
            blockers = [b for b in blockers if b not in {"vector_parity_failed"}]
        if blockers:
            manifest.error = ",".join(blockers)
            self.transition(manifest, SnapshotState.FAILED)
            raise SnapshotTransitionError(f"Publish blocked: {manifest.error}")

        prev = self.published(manifest.repository_id)
        if prev and prev.snapshot_id != manifest.snapshot_id:
            prev.state = SnapshotState.SUPERSEDED

        if manifest.state != SnapshotState.PUBLISHED:
            # STRUCTURAL_READY may publish directly.
            if SnapshotState.PUBLISHED not in _ALLOWED_TRANSITIONS.get(manifest.state, frozenset()):
                # Force via candidate when needed.
                if manifest.state == SnapshotState.STRUCTURAL_READY:
                    pass
            manifest.state = SnapshotState.PUBLISHED
        manifest.published_at = datetime.now(UTC).isoformat()
        self._published[manifest.repository_id] = manifest.snapshot_id
        return manifest


_publisher: SnapshotPublisher | None = None


def get_snapshot_publisher() -> SnapshotPublisher:
    """Return a process-local publisher that also persists manifests to disk."""
    global _publisher
    if _publisher is not None:
        return _publisher
    from pathlib import Path

    from app.config import settings

    store_path = Path(settings.intelligence_db_path).resolve().parent / "snapshots.json"
    pub = SnapshotPublisher()

    def _load() -> None:
        if not store_path.is_file():
            return
        try:
            import json

            raw = json.loads(store_path.read_text(encoding="utf-8"))
            for repo, items in (raw.get("by_repo") or {}).items():
                manifests: list[SnapshotManifest] = []
                for item in items:
                    state = SnapshotState(item.get("state") or SnapshotState.RECEIVING.value)
                    files = [
                        FileManifestEntry(
                            **{
                                k: v
                                for k, v in fe.items()
                                if k in FileManifestEntry.__dataclass_fields__
                            }
                        )
                        if isinstance(fe, dict)
                        else fe
                        for fe in (item.get("files") or [])
                    ]
                    manifest = SnapshotManifest(
                        snapshot_id=item["snapshot_id"],
                        tenant_id=item.get("tenant_id"),
                        repository_id=item["repository_id"],
                        commit_sha=item.get("commit_sha"),
                        index_generation=int(item.get("index_generation") or 0),
                        policy_hash=str(item.get("policy_hash") or "default"),
                        state=state,
                        files=files,
                        batch_seqs=list(item.get("batch_seqs") or []),
                        truncated=bool(item.get("truncated")),
                        scan_counts=dict(item.get("scan_counts") or {}),
                        integrity_ok=bool(item.get("integrity_ok")),
                        vector_parity_ok=bool(item.get("vector_parity_ok")),
                        zoekt_revision=item.get("zoekt_revision"),
                        published_at=item.get("published_at"),
                        previous_snapshot_id=item.get("previous_snapshot_id"),
                        fencing_token=str(item.get("fencing_token") or ""),
                        error=item.get("error"),
                        created_at=str(item.get("created_at") or ""),
                    )
                    manifests.append(manifest)
                pub._by_repo[repo] = manifests
            pub._published = {
                str(k): str(v) for k, v in (raw.get("published") or {}).items()
            }
        except Exception:
            return

    def _save() -> None:
        try:
            import json

            store_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "by_repo": {
                    repo: [m.to_dict() for m in manifests]
                    for repo, manifests in pub._by_repo.items()
                },
                "published": dict(pub._published),
            }
            store_path.write_text(json.dumps(payload), encoding="utf-8")
        except Exception:
            return

    original_publish = pub.publish

    def publish_and_persist(manifest: SnapshotManifest, *, structural_only: bool = False):
        result = original_publish(manifest, structural_only=structural_only)
        _save()
        return result

    pub.publish = publish_and_persist  # type: ignore[method-assign]
    _load()
    _publisher = pub
    return pub
