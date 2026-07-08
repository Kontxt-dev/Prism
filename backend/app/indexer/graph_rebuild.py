"""Rebuild dependency edges from persisted imports_json."""
from __future__ import annotations

from uuid import UUID

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.project import ProjectEdge, ProjectFile
from app.indexer.graph_builder import EdgeRecord, build_edges_for_file
from app.indexer.import_resolver import build_path_index, resolve_import
from app.indexer.structural_parser import ImportRef, ParseResult
from sqlalchemy import select


async def rebuild_project_graph(session: AsyncSession, project_id: UUID) -> int:
    """Recompute all import edges from stored file metadata."""
    result = await session.execute(
        select(ProjectFile).where(ProjectFile.project_id == project_id)
    )
    files = list(result.scalars().all())
    if not files:
        return 0

    all_paths = {f.path for f in files}
    path_index = build_path_index(all_paths)
    edges: list[EdgeRecord] = []
    seen: set[tuple[str, str, str | None]] = set()

    for f in files:
        imports_raw = (f.imports_json or {}).get("imports", [])
        if not imports_raw:
            continue
        imports: list[ImportRef] = []
        for item in imports_raw:
            module = item.get("module", "")
            if not module:
                continue
            imp = ImportRef(
                module=module,
                line=item.get("line", 0),
                symbol=item.get("symbol"),
                resolved_path=item.get("resolved_path")
                or resolve_import(module, f.path, f.language, path_index, all_paths),
            )
            imports.append(imp)

        pr = ParseResult(path=f.path, language=f.language, imports=imports)
        for edge in build_edges_for_file(pr, all_paths, path_index):
            key = (edge.from_path, edge.to_path, edge.symbol or "")
            if key in seen:
                continue
            seen.add(key)
            edges.append(edge)

    await session.execute(delete(ProjectEdge).where(ProjectEdge.project_id == project_id))
    for edge in edges:
        session.add(
            ProjectEdge(
                project_id=project_id,
                from_path=edge.from_path,
                to_path=edge.to_path,
                edge_type=edge.edge_type,
                symbol=edge.symbol,
                line=edge.line,
            )
        )
    await session.flush()
    return len(edges)
