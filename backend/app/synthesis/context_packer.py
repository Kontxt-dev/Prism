"""Context Packer — adaptive tiered packing with token budget.

Assigns each candidate file to a tier based on score and available budget:
  Tier 1 (full)     — full source or matched symbol bodies ± 60 lines
  Tier 2 (slice)    — matched symbols only ± 15 lines (line ranges from index)
  Tier 3 (metadata) — path, domain, symbol list, imports only
  Tier 4 (graph)    — import edge strings only

Budget is consumed top-down. All candidates appear in PackedContext in some tier.
Tier 1/2 require live disk reads (via source_loader).
Tier 3/4 use only data from the structural index (no disk I/O).
"""
from __future__ import annotations

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.repositories.project_repository import ProjectFileRepository, ProjectEdgeRepository
from app.schemas.synthesis import (
    ErrorContext,
    PackedContext,
    PackedFile,
    ScoredFile,
    ScoredSymbol,
    TicketContext,
)
from app.synthesis.source_loader import (
    estimate_tokens,
    extract_symbol_slice,
    load_file_content,
)

logger = get_logger(__name__)

# Default budget — safe for gemini-2.0-flash (1M ctx) but keeps cost down
DEFAULT_TOKEN_BUDGET = 24_000
_FULL_FILE_MAX_LINES = 500   # files larger than this get sliced even at Tier 1
_SLICE_CONTEXT = 60          # lines of context around symbol for Tier 1
_SLICE_SMALL_CONTEXT = 15    # lines of context for Tier 2


async def pack_context(
    project_id: UUID,
    task: str,
    task_type: str,
    candidates: list[ScoredFile],
    session: AsyncSession,
    root_path: str,
    *,
    error_context: ErrorContext | None = None,
    ticket_context: TicketContext | None = None,
    hot_context: dict | None = None,
    token_budget: int = DEFAULT_TOKEN_BUDGET,
) -> PackedContext:
    """Build a PackedContext from ranked candidates within token_budget."""

    file_repo = ProjectFileRepository(session)
    edge_repo = ProjectEdgeRepository(session)

    # Pre-load all file records for import edge info
    all_files = await file_repo.list_for_project(project_id, limit=50000)
    file_db_map = {f.path: f for f in all_files}

    # Pre-load import edges for all candidate paths
    candidate_paths = {c.path for c in candidates}
    edge_neighbors = await edge_repo.neighbors(project_id, candidate_paths, hops=1, limit=500)

    packed_files: list[PackedFile] = []
    remaining_budget = token_budget

    for candidate in candidates:
        if remaining_budget <= 200:
            # Absolute minimum — add remaining as graph tier
            pf = await _pack_graph_tier(candidate, file_db_map)
            packed_files.append(pf)
            continue

        tier = _choose_tier(candidate, remaining_budget, hot_context, error_context)

        if tier == "full":
            pf = await _pack_full_tier(candidate, root_path, file_db_map, hot_context, project_id)
        elif tier == "slice":
            pf = await _pack_slice_tier(candidate, root_path, file_db_map, project_id)
        elif tier == "metadata":
            pf = _pack_metadata_tier(candidate, file_db_map)
        else:
            pf = await _pack_graph_tier(candidate, file_db_map)

        remaining_budget -= pf.token_estimate
        packed_files.append(pf)

    # Fetch stack_json for project
    from app.repositories.project_repository import ProjectRepository
    proj_repo = ProjectRepository(session)
    project = await proj_repo.get_by_id(project_id)
    stack = (project.stack_json or {}) if project else {}

    total_tokens = sum(pf.token_estimate for pf in packed_files)

    return PackedContext(
        project_id=project_id,
        task=task,
        task_type=task_type,
        stack=stack,
        files=packed_files,
        error_context=error_context,
        ticket_context=ticket_context,
        hot_context=hot_context or {},
        total_tokens=total_tokens,
    )


def _choose_tier(
    candidate: ScoredFile,
    remaining_budget: int,
    hot_context: dict | None,
    error_context: ErrorContext | None,
) -> str:
    """Pick tier based on score, budget, and context signals."""
    # Always Tier 1 for stack anchors
    if error_context and "stack_anchor" in candidate.match_reason:
        return "full" if remaining_budget > 3000 else "slice"

    # Always Tier 1 for user's active selection
    if hot_context:
        sel = hot_context.get("selection")
        if sel and sel.get("path") == candidate.path:
            return "full" if remaining_budget > 3000 else "slice"

    # Budget-aware tier assignment
    if candidate.score >= 0.07:
        if remaining_budget > 6000:
            return "full"
        elif remaining_budget > 2000:
            return "slice"
        else:
            return "metadata"
    elif candidate.score >= 0.03:
        if remaining_budget > 2000:
            return "slice"
        else:
            return "metadata"
    elif candidate.score >= 0.01:
        return "metadata"
    else:
        return "graph"


async def _pack_full_tier(
    candidate: ScoredFile,
    root_path: str,
    file_db_map: dict,
    hot_context: dict | None,
    project_id: UUID,
) -> PackedFile:
    """Full file or best-effort symbol region."""
    content_bytes = await load_file_content(candidate.path, root_path, project_id=project_id)
    content_str = ""
    if content_bytes:
        lines = content_bytes.decode("utf-8", errors="ignore").splitlines()
        if len(lines) <= _FULL_FILE_MAX_LINES:
            content_str = "\n".join(lines)
        else:
            # Large file: extract regions around matched symbols
            slices: list[str] = []
            used_lines: set[int] = set()
            for sym in candidate.matched_symbols:
                start = max(0, sym.line_start - 1 - _SLICE_CONTEXT)
                end = min(len(lines), sym.line_end + _SLICE_CONTEXT)
                region_lines = set(range(start, end))
                if not region_lines & used_lines:  # no major overlap
                    slices.append("\n".join(lines[start:end]))
                    used_lines.update(region_lines)
            if slices:
                content_str = "\n\n# ... (other regions omitted) ...\n\n".join(slices)
            else:
                # No matched symbols — take first 300 lines
                content_str = "\n".join(lines[:300])
    else:
        # Can't read — downgrade to metadata
        return _pack_metadata_tier(candidate, file_db_map)

    db_file = file_db_map.get(candidate.path)
    imports = _extract_imports(db_file)

    tokens = estimate_tokens(content_str)
    return PackedFile(
        path=candidate.path,
        language=candidate.language,
        domain=candidate.domain,
        tier="full",
        content=content_str,
        symbols=candidate.matched_symbols,
        imports=imports,
        token_estimate=tokens,
    )


async def _pack_slice_tier(
    candidate: ScoredFile,
    root_path: str,
    file_db_map: dict,
    project_id: UUID,
) -> PackedFile:
    """Symbol slices only — ±15 lines around each matched symbol."""
    db_file = file_db_map.get(candidate.path)
    content_bytes = await load_file_content(candidate.path, root_path, project_id=project_id)
    slices: list[str] = []

    if content_bytes and candidate.matched_symbols:
        for sym in candidate.matched_symbols[:5]:  # max 5 symbols per file
            snippet = extract_symbol_slice(content_bytes, sym.line_start, sym.line_end, _SLICE_SMALL_CONTEXT)
            if snippet:
                header = f"# {sym.name} ({sym.kind}) lines {sym.line_start}–{sym.line_end}"
                slices.append(f"{header}\n{snippet}")
    elif content_bytes and db_file and db_file.symbols_json:
        # No matched symbols but we have index — take first few exports
        syms = db_file.symbols_json.get("symbols", [])
        exported = [s for s in syms if s.get("is_exported")][:3]
        for sym in exported:
            snippet = extract_symbol_slice(
                content_bytes,
                sym.get("line_start", sym.get("line", 1)),
                sym.get("line_end", sym.get("line", 1)),
                _SLICE_SMALL_CONTEXT,
            )
            if snippet:
                header = f"# {sym['name']} ({sym.get('kind','?')}) lines {sym.get('line_start',0)}–{sym.get('line_end',0)}"
                slices.append(f"{header}\n{snippet}")

    content_str = "\n\n".join(slices) if slices else ""
    imports = _extract_imports(db_file)

    tokens = estimate_tokens(content_str) + 50  # overhead for path/imports
    return PackedFile(
        path=candidate.path,
        language=candidate.language,
        domain=candidate.domain,
        tier="slice",
        content=content_str or None,
        symbols=candidate.matched_symbols,
        imports=imports,
        token_estimate=max(tokens, 100),
    )


def _pack_metadata_tier(candidate: ScoredFile, file_db_map: dict) -> PackedFile:
    """Path + symbol list + imports — no disk I/O."""
    db_file = file_db_map.get(candidate.path)
    imports = _extract_imports(db_file)
    sym_names = [s.name for s in candidate.matched_symbols]
    if not sym_names and db_file and db_file.symbols_json:
        sym_names = [
            s.get("name", "") for s in db_file.symbols_json.get("symbols", [])[:10]
        ]
    tokens = 30 + len(sym_names) * 5 + len(imports) * 8
    return PackedFile(
        path=candidate.path,
        language=candidate.language,
        domain=candidate.domain,
        tier="metadata",
        content=None,
        symbols=candidate.matched_symbols,
        imports=imports,
        token_estimate=tokens,
    )


async def _pack_graph_tier(candidate: ScoredFile, file_db_map: dict) -> PackedFile:
    """Import edges only — cheapest representation."""
    db_file = file_db_map.get(candidate.path)
    imports = _extract_imports(db_file)
    edges = [f"{candidate.path} → {imp}" for imp in imports[:10]]
    return PackedFile(
        path=candidate.path,
        language=candidate.language,
        domain=candidate.domain,
        tier="graph",
        content=None,
        symbols=[],
        imports=imports,
        graph_edges=edges,
        token_estimate=20 + len(edges) * 10,
    )


def _extract_imports(db_file) -> list[str]:
    if db_file is None or not db_file.imports_json:
        return []
    imports_data = db_file.imports_json.get("imports", [])
    result: list[str] = []
    for imp in imports_data[:20]:
        resolved = imp.get("resolved_path") or imp.get("module", "")
        if resolved:
            result.append(resolved)
    return result
