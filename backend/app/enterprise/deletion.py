"""Best-effort repository deletion propagation across intelligence stores."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from app.enterprise.authz import AuthContext, get_authorization_service


async def propagate_repository_deletion(
    repository_id: str,
    *,
    dry_run: bool = False,
    auth_ctx: AuthContext | None = None,
) -> dict[str, Any]:
    """Record (and optionally execute) deletes across intelligence backends.

    Returns a receipt describing intended/completed work. Failures are captured
    per-channel rather than raising, so callers can continue cleanup.
    """
    rid = str(repository_id)
    receipt: dict[str, Any] = {
        "repository_id": rid,
        "dry_run": dry_run,
        "intelligence_store": {"status": "skipped"},
        "qdrant": {"status": "skipped"},
        "zoekt": {"status": "noted", "note": "Zoekt index eviction is external; schedule rebuild/drop"},
        "caches": {"status": "skipped"},
        "errors": [],
    }

    # Intelligence SQLite: symbols / chunks / edges / files.
    try:
        from app.intelligence.dependencies import get_intelligence_repository

        repo = get_intelligence_repository()
        intended = {
            "tables": [
                "symbols",
                "code_chunks",
                "symbol_edges",
                "files",
                "symbols_fts",
                "project_index",
                "sync_batches",
                "graph_snapshots",
            ],
            "project_id": rid,
        }
        receipt["intelligence_store"] = {
            "status": "planned" if dry_run else "deleted",
            "intended": intended,
        }
        if not dry_run:
            repo.delete_project_data(rid)
            try:
                repo.hard_delete_tombstones(rid, older_than_days=0)
            except Exception as exc:  # noqa: BLE001 — best-effort
                receipt["errors"].append({"channel": "intelligence_tombstones", "error": str(exc)})
    except Exception as exc:  # noqa: BLE001
        receipt["intelligence_store"] = {"status": "error", "error": str(exc)}
        receipt["errors"].append({"channel": "intelligence_store", "error": str(exc)})

    # Qdrant vectors keyed by project_id.
    try:
        from app.infrastructure.qdrant_client import get_vector_store

        vector_store = get_vector_store()
        if vector_store is None:
            receipt["qdrant"] = {"status": "unavailable"}
        elif not _looks_uuid(rid):
            receipt["qdrant"] = {
                "status": "skipped",
                "reason": "repository_id is not a UUID",
            }
        else:
            receipt["qdrant"] = {
                "status": "planned" if dry_run else "deleted",
                "filter": {"project_id": rid},
            }
            if not dry_run:
                vector_store.delete_project(UUID(rid))
    except Exception as exc:  # noqa: BLE001
        receipt["qdrant"] = {"status": "error", "error": str(exc)}
        receipt["errors"].append({"channel": "qdrant", "error": str(exc)})

    # In-process caches / calibration.
    try:
        cleared: list[str] = []
        try:
            from app.work.linker_calibration import LinkerCalibrationService

            if not dry_run and _looks_uuid(rid):
                LinkerCalibrationService.invalidate_cache(UUID(rid))
            cleared.append("linker_calibration")
        except Exception as exc:  # noqa: BLE001
            receipt["errors"].append({"channel": "linker_calibration", "error": str(exc)})
        receipt["caches"] = {
            "status": "planned" if dry_run else "cleared",
            "cleared": cleared,
        }
    except Exception as exc:  # noqa: BLE001
        receipt["caches"] = {"status": "error", "error": str(exc)}
        receipt["errors"].append({"channel": "caches", "error": str(exc)})

    if auth_ctx is not None:
        try:
            get_authorization_service().audit(
                ctx=auth_ctx,
                action="repository.delete.propagate",
                resource_type="repository",
                resource_id=rid,
                details={"dry_run": dry_run, "receipt_summary": _summary(receipt)},
            )
            receipt["audit"] = {"status": "recorded"}
        except Exception as exc:  # noqa: BLE001
            receipt["audit"] = {"status": "error", "error": str(exc)}
            receipt["errors"].append({"channel": "audit", "error": str(exc)})

    return receipt


def _looks_uuid(value: str) -> bool:
    try:
        UUID(value)
        return True
    except ValueError:
        return False


def _summary(receipt: dict[str, Any]) -> dict[str, Any]:
    return {
        key: (val.get("status") if isinstance(val, dict) else val)
        for key, val in receipt.items()
        if key not in {"errors", "repository_id"}
    }
