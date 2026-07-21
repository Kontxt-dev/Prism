"""Continuous index integrity checks beyond vector point presence."""

from __future__ import annotations

from typing import Any

from app.core.logging import get_logger
from app.intelligence.repository import IntelligenceRepository

logger = get_logger(__name__)


def reconcile_index_integrity(
    repo: IntelligenceRepository,
    project_id: str,
) -> dict[str, Any]:
    """
    Verify structural consistency of an indexed project.

    Returns a report with issue counts. Does not mutate except via caller hooks;
    orphan detection is read-only here so operators can decide remediation.
    """
    issues: list[dict[str, Any]] = []

    files = repo.list_files(project_id)
    active_paths = {f["path"] for f in files if f.get("status", "active") == "active" or "status" not in f}
    # list_files may not include status — treat all returned as active.
    if files and "status" not in files[0]:
        active_paths = {f["path"] for f in files}

    symbols = repo.list_active_symbols_detailed(project_id)
    chunks = repo.list_active_code_chunks(project_id)
    edges = repo.list_active_edges(project_id)
    symbol_ids = {s["symbol_id"] for s in symbols if s.get("symbol_id")}

    orphan_symbols = [s for s in symbols if s.get("file_path") and s["file_path"] not in active_paths]
    if orphan_symbols:
        issues.append(
            {
                "code": "symbol_path_orphan",
                "count": len(orphan_symbols),
                "sample": [s.get("symbol_id") for s in orphan_symbols[:5]],
            }
        )

    orphan_chunks = [c for c in chunks if c.get("file_path") and c["file_path"] not in active_paths]
    if orphan_chunks:
        issues.append(
            {
                "code": "chunk_path_orphan",
                "count": len(orphan_chunks),
                "sample": [c.get("chunk_id") for c in orphan_chunks[:5]],
            }
        )

    dangling_chunk_symbols = [
        c for c in chunks if c.get("symbol_id") and c["symbol_id"] not in symbol_ids
    ]
    if dangling_chunk_symbols:
        issues.append(
            {
                "code": "chunk_symbol_dangling",
                "count": len(dangling_chunk_symbols),
                "sample": [c.get("chunk_id") for c in dangling_chunk_symbols[:5]],
            }
        )

    dangling_edges = [
        e
        for e in edges
        if (e.get("from_symbol_id") and e["from_symbol_id"] not in symbol_ids)
        or (e.get("to_symbol_id") and e["to_symbol_id"] not in symbol_ids)
    ]
    if dangling_edges:
        issues.append(
            {
                "code": "edge_symbol_dangling",
                "count": len(dangling_edges),
                "sample": [e.get("edge_id") for e in dangling_edges[:5]],
            }
        )

    manifests = repo.list_latest_manifests(project_id)
    published = repo.get_published_manifest(project_id)
    gap = repo.find_batch_sequence_gap(project_id)
    if gap is not None:
        issues.append({"code": "batch_sequence_gap", "count": 1, "detail": gap})

    precise = repo.count_precise_coverage(project_id)
    report = {
        "project_id": project_id,
        "ok": len(issues) == 0,
        "issue_count": len(issues),
        "issues": issues,
        "stats": {
            "files": len(active_paths),
            "symbols": len(symbols),
            "chunks": len(chunks),
            "edges": len(edges),
            "manifest_streams": len(manifests),
            "published_manifest_id": (published or {}).get("manifest_id"),
            "precise_symbols": precise.get("precise_symbol_count", 0),
        },
    }
    if issues:
        logger.warning(
            "index.integrity_issues",
            project_id=project_id,
            issue_count=len(issues),
            codes=[i["code"] for i in issues],
        )
    else:
        logger.info("index.integrity_ok", project_id=project_id)
    return report
