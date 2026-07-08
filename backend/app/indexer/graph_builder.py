"""Build and persist dependency edges from parsed file imports."""
from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.project import ProjectEdge
from app.indexer.import_resolver import build_path_index, resolve_import
from app.indexer.structural_parser import ParseResult


@dataclass
class EdgeRecord:
    from_path: str
    to_path: str
    edge_type: str = "import"
    symbol: str | None = None
    line: int | None = None


def build_edges_for_file(
    parse_result: ParseResult,
    all_paths: set[str],
    path_index: dict[str, str] | None = None,
) -> list[EdgeRecord]:
    idx = path_index or build_path_index(all_paths)
    edges: list[EdgeRecord] = []
    seen: set[tuple[str, str, str | None]] = set()

    for imp in parse_result.imports:
        target = imp.resolved_path or resolve_import(
            imp.module,
            parse_result.path,
            parse_result.language,
            idx,
            all_paths,
        )
        if not target or target == parse_result.path:
            continue
        key = (parse_result.path, target, imp.symbol)
        if key in seen:
            continue
        seen.add(key)
        edges.append(
            EdgeRecord(
                from_path=parse_result.path,
                to_path=target,
                edge_type="import",
                symbol=imp.symbol,
                line=imp.line,
            )
        )
    return edges


def build_edges_batch(
    parse_results: list[ParseResult],
    all_paths: set[str],
) -> list[EdgeRecord]:
    idx = build_path_index(all_paths)
    all_edges: list[EdgeRecord] = []
    for pr in parse_results:
        all_edges.extend(build_edges_for_file(pr, all_paths, idx))
    return all_edges


async def replace_edges_for_paths(
    session: AsyncSession,
    project_id: UUID,
    from_paths: set[str],
    edges: list[EdgeRecord],
) -> None:
    if from_paths:
        await session.execute(
            delete(ProjectEdge).where(
                ProjectEdge.project_id == project_id,
                ProjectEdge.from_path.in_(from_paths),
            )
        )
    seen: set[tuple[str, str, str, str | None]] = set()
    for edge in edges:
        sym = edge.symbol or ""
        key = (edge.from_path, edge.to_path, edge.edge_type, sym)
        if key in seen:
            continue
        seen.add(key)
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


async def delete_edges_for_paths(
    session: AsyncSession,
    project_id: UUID,
    paths: set[str],
) -> None:
    if not paths:
        return
    await session.execute(
        delete(ProjectEdge).where(
            ProjectEdge.project_id == project_id,
            ProjectEdge.from_path.in_(paths),
        )
    )
    await session.execute(
        delete(ProjectEdge).where(
            ProjectEdge.project_id == project_id,
            ProjectEdge.to_path.in_(paths),
        )
    )
    await session.flush()
