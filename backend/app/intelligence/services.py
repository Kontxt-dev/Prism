from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any
from uuid import UUID

from app.core.enums import IndexStatus
from app.core.logging import get_logger
from app.infrastructure.llm_gateway import get_enrich_llm_gateway, get_llm_gateway
from app.infrastructure.qdrant_client import get_vector_store
from app.infrastructure.zoekt_client import get_zoekt_client
from app.intelligence.analytics import (
    build_networkx_graph,
    god_nodes,
    graph_diff,
    suggest_questions,
    surprising_connections,
)
from app.intelligence.chunks import build_chunks_for_symbols
from app.intelligence.cluster import community_labels, detect_communities
from app.intelligence.document_chunks import build_document_chunks, is_document_language
from app.intelligence.embedder import (
    EmbeddingUnavailable,
    build_embed_text,
    embed_texts_async,
    get_effective_embed_model,
)
from app.intelligence.file_class import classify_file
from app.intelligence.file_listing import ListingResult, build_listing
from app.intelligence.file_reader import (
    MAX_READ_LINES,
    OUTLINE_SYMBOL_LIMIT,
    FileReadResult,
    build_file_read,
    file_candidates,
    resolve_file,
    strip_chunk_header,
)
from app.intelligence.graph_build import (
    _drop_superseded_ambiguous_calls,
    build_cross_file_edges,
    build_file_payload,
)
from app.intelligence.grep_search import MAX_GREP_MATCHES, GrepResult, build_grep
from app.intelligence.hashing import (
    build_merkle_root,
    normalize_newlines,
    sha256_hex,
    sha256_text,
)
from app.intelligence.parse_cache import file_content_hash, load_cached, save_cached
from app.intelligence.parser import (
    parse_file,
    parsed_from_cache_dict,
    parsed_to_cache_dict,
)
from app.intelligence.repo_map import build_repo_map, seed_symbol_ids_from_hits
from app.intelligence.repository import IntelligenceRepository, qdrant_point_id
from app.intelligence.scanner import scan_directory, should_skip_parse_path
from app.intelligence.scip import load_precise_index_for_root
from app.intelligence.zoekt_scope import (
    load_zoekt_legacy_basenames,
    persist_zoekt_aliases_cache,
    write_zoekt_project_name,
    zoekt_repo_filter_candidates,
)

logger = get_logger(__name__)

_CONTEXT_SKIP_FILENAMES = frozenset(
    {
        "package-lock.json",
        "pnpm-lock.yaml",
        "yarn.lock",
        "poetry.lock",
        "Cargo.lock",
        "composer.lock",
        "Gemfile.lock",
        "go.sum",
    }
)


def _is_context_enrichment_skippable(file_path: str) -> bool:
    return Path(file_path).name in _CONTEXT_SKIP_FILENAMES

_PARSE_CACHE_ROOT = Path("/data/parse-cache")
_PARSER_WARNINGS: set[str] = set()


def _hash_file(path: Path) -> str:
    return sha256_hex(normalize_newlines(path.read_bytes()))


def _warn_unsupported_language(language: str, path: str) -> None:
    key = f"{language}:{path}"
    if key in _PARSER_WARNINGS:
        return
    _PARSER_WARNINGS.add(key)
    logger.warning(
        "index.parser_language_unsupported_or_failed",
        language=language,
        path=path,
    )


class ScanService:
    def build_index_payload(
        self,
        *,
        project_id: UUID,
        root_path: str,
        parsed_files: list[str] | None = None,
        cache_root: Path | None = None,
        provenance: str = "remote",
        skip_paths: set[str] | None = None,
    ) -> dict[str, Any]:
        pid = str(project_id)
        try:
            write_zoekt_project_name(root_path, pid)
            persist_zoekt_aliases_cache(pid, root_path)
        except OSError:
            pass
        scan = scan_directory(root_path, content_hasher=_hash_file)
        merkle_root = build_merkle_root({f.path: f.content_hash for f in scan.files})

        files: list[dict[str, Any]] = []
        symbols: list[dict[str, Any]] = []
        edges: list[dict[str, Any]] = []
        file_sources: dict[str, str] = {}
        symbols_by_file: dict[str, list[dict[str, Any]]] = {}
        imports_by_file: dict[str, list[str]] = {}

        cache_base = cache_root or _PARSE_CACHE_ROOT / pid
        skip = skip_paths or set()

        target_files = scan.files
        if parsed_files is not None:
            allowed = set(parsed_files)
            target_files = [f for f in scan.files if f.path in allowed]

        for scanned in target_files:
            if scanned.path in skip:
                continue
            file_entry = self._file_entry(scanned.path, scanned.content_hash, scanned.language, provenance)
            files.append(file_entry)
            try:
                raw = scanned.absolute_path.read_bytes()
                source = raw.decode("utf-8", errors="replace")
            except OSError:
                continue
            file_sources[scanned.path] = source

            # Document/config files: inventory + document chunks only (no tree-sitter).
            if is_document_language(scanned.language):
                continue

            content_hash = file_content_hash(raw)
            cached = load_cached(cache_base, content_hash)
            if cached is not None:
                parsed = parsed_from_cache_dict(scanned.path, scanned.language or "python", cached)
            else:
                parsed = parse_file(scanned.path, scanned.language or "python", source)
                save_cached(cache_base, content_hash, parsed_to_cache_dict(parsed))
            if not parsed.symbols and scanned.language not in {
                "python",
                "javascript",
                "typescript",
                "go",
            }:
                _warn_unsupported_language(scanned.language or "unknown", scanned.path)

            file_syms, file_edges, _ = build_file_payload(
                project_id=pid, path=scanned.path, parsed=parsed
            )
            symbols.extend(file_syms)
            edges.extend(file_edges)
            symbols_by_file[scanned.path] = file_syms
            imports_by_file[scanned.path] = parsed.imports

        cross_edges = build_cross_file_edges(
            project_id=pid,
            symbols_by_file=symbols_by_file,
            imports_by_file=imports_by_file,
            edges=edges,
            root_path=None,  # SCIP loaded once below for edges + first-class store
        )
        resolved_calls = [
            e for e in cross_edges if e.get("edge_type") == "calls" and e.get("to_symbol_id")
        ]
        edges = _drop_superseded_ambiguous_calls(edges, resolved_calls)
        edges.extend(cross_edges)

        document_chunks: list[dict[str, Any]] = []
        for file_entry in files:
            lang = file_entry.get("language")
            path = file_entry["path"]
            if not is_document_language(lang):
                continue
            source = file_sources.get(path)
            if not source:
                continue
            document_chunks.extend(
                build_document_chunks(
                    project_id=pid,
                    path=path,
                    language=lang,
                    source=source,
                    source_stream=file_entry.get("source_stream"),
                )
            )

        precise = load_precise_index_for_root(root_path, symbols_by_file=symbols_by_file)
        if precise.get("edges"):
            edges.extend(precise["edges"])

        return {
            "merkle_root": merkle_root,
            "files": files,
            "symbols": symbols,
            "edges": edges,
            "file_sources": file_sources,
            "document_chunks": document_chunks,
            "precise_symbols": precise.get("precise_symbols") or [],
            "precise_occurrences": precise.get("precise_occurrences") or [],
            "file_count": len(files),
            "symbol_count": len(symbols),
            "skipped": scan.skipped,
        }

    def build_payload_from_contents(
        self,
        *,
        project_id: UUID,
        entries: list[dict[str, Any]],
        provenance: str = "local",
        cache_root: Path | None = None,
    ) -> dict[str, Any]:
        pid = str(project_id)
        files: list[dict[str, Any]] = []
        symbols: list[dict[str, Any]] = []
        edges: list[dict[str, Any]] = []
        file_sources: dict[str, str] = {}
        symbols_by_file: dict[str, list[dict[str, Any]]] = {}
        imports_by_file: dict[str, list[str]] = {}
        cache_base = cache_root or _PARSE_CACHE_ROOT / pid

        for entry in entries:
            path = entry["path"]
            content = entry.get("content") or ""
            from app.intelligence.secret_gate import gate_file_for_index

            action, gated_content, reason = gate_file_for_index(path, content)
            if action == "deny":
                logger.info(
                    "index.secret_gate.denied",
                    path=path,
                    reason=reason,
                    project_id=pid,
                )
                continue
            if action == "redact":
                content = gated_content or ""
                logger.info(
                    "index.secret_gate.redacted",
                    path=path,
                    reason=reason,
                    project_id=pid,
                )
            language = entry.get("language") or "python"
            content_hash = entry.get("content_hash") or sha256_hex(
                normalize_newlines(content.encode("utf-8"))
            )
            files.append(self._file_entry(path, content_hash, language, provenance))

            raw = content.encode("utf-8")
            file_sources[path] = content
            if is_document_language(language):
                continue
            # Skip minified build artifacts — tree-sitter can hang for minutes on them.
            if should_skip_parse_path(path):
                continue
            cached = load_cached(cache_base, file_content_hash(raw))
            if cached is not None:
                parsed = parsed_from_cache_dict(path, language, cached)
            else:
                parsed = parse_file(path, language, content)
                save_cached(cache_base, file_content_hash(raw), parsed_to_cache_dict(parsed))

            file_syms, file_edges, _ = build_file_payload(project_id=pid, path=path, parsed=parsed)
            symbols.extend(file_syms)
            edges.extend(file_edges)
            symbols_by_file[path] = file_syms
            imports_by_file[path] = parsed.imports

        cross_edges = build_cross_file_edges(
            project_id=pid,
            symbols_by_file=symbols_by_file,
            imports_by_file=imports_by_file,
            edges=edges,
        )
        resolved_calls = [
            e for e in cross_edges if e.get("edge_type") == "calls" and e.get("to_symbol_id")
        ]
        edges = _drop_superseded_ambiguous_calls(edges, resolved_calls)
        edges.extend(cross_edges)
        merkle_root = build_merkle_root({f["path"]: f["content_hash"] for f in files})
        document_chunks: list[dict[str, Any]] = []
        for file_entry in files:
            lang = file_entry.get("language")
            path = file_entry["path"]
            if not is_document_language(lang):
                continue
            source = file_sources.get(path)
            if not source:
                continue
            document_chunks.extend(
                build_document_chunks(
                    project_id=pid,
                    path=path,
                    language=lang,
                    source=source,
                    source_stream=file_entry.get("source_stream"),
                )
            )
        return {
            "merkle_root": merkle_root,
            "files": files,
            "symbols": symbols,
            "edges": edges,
            "file_sources": file_sources,
            "document_chunks": document_chunks,
            "file_count": len(files),
            "symbol_count": len(symbols),
        }

    @staticmethod
    def _file_entry(path: str, content_hash: str, language: str | None, provenance: str) -> dict[str, Any]:
        file_class = classify_file(path)
        entry: dict[str, Any] = {
            "path": path,
            "content_hash": content_hash,
            "language": language,
            "domain": _infer_domain(path, file_class=file_class),
            "file_class": file_class,
            "source_stream": provenance,
        }
        if provenance == "local":
            entry["local_hash"] = content_hash
        else:
            entry["remote_hash"] = content_hash
        return entry


def _infer_domain(path: str, *, file_class: str | None = None) -> str | None:
    if file_class == "test":
        return "test"
    if file_class == "vendor":
        return "vendor"
    if file_class == "generated":
        return "generated"
    if file_class == "document":
        return "docs"
    if file_class == "config":
        return "config"
    lowered = path.lower().replace("\\", "/")
    if "/test" in lowered or lowered.startswith("test") or "_test." in lowered:
        return "test"
    if "/api/" in lowered or "/routes/" in lowered:
        return "api"
    if "/frontend/" in lowered or "/components/" in lowered:
        return "frontend"
    if "/db/" in lowered or "/models/" in lowered:
        return "database"
    return None


class GraphAnalysisService:
    def __init__(self, repository: IntelligenceRepository) -> None:
        self._repo = repository

    def analyze_project(self, project_id: UUID, *, batch_seq: int | None = None) -> dict[str, Any]:
        pid = str(project_id)
        symbols = self._repo.list_active_symbols(pid)
        edges = self._repo.list_active_edges(pid)
        if not symbols:
            return {"god_nodes": [], "surprising_connections": [], "suggested_questions": [], "communities": []}

        old_snapshot = self._repo.get_latest_snapshot(pid)
        diff_result = None
        if old_snapshot:
            diff_result = graph_diff(
                old_snapshot.get("symbols", []),
                old_snapshot.get("edges", []),
                symbols,
                edges,
            )

        node_ids = [s["symbol_id"] for s in symbols]
        edge_pairs = [
            (e["from_symbol_id"], e["to_symbol_id"])
            for e in edges
            if e.get("to_symbol_id")
        ]
        communities = detect_communities(node_ids, edge_pairs)
        self._repo.update_communities(pid, communities)

        for sym in symbols:
            sym["community_id"] = communities.get(sym["symbol_id"])

        g, meta = build_networkx_graph(symbols, edges)
        comm_labels = community_labels(g, communities, meta)
        gods = god_nodes(g, meta)
        surprises = surprising_connections(g, meta, communities)
        questions = suggest_questions(g, meta, communities, comm_labels)

        community_summary = [
            {
                "community_id": cid,
                "label": comm_labels.get(cid, f"Community {cid}"),
                "symbol_count": len([n for n, c in communities.items() if c == cid]),
                "top_symbols": [
                    s["qualified_name"]
                    for s in symbols
                    if communities.get(s["symbol_id"]) == cid
                ][:5],
            }
            for cid in sorted(set(communities.values()))
        ]

        insights = {
            "god_nodes": gods,
            "surprising_connections": surprises,
            "suggested_questions": questions,
            "communities": community_summary,
            "graph_diff": diff_result,
        }
        self._repo.save_insights(pid, insights)
        if batch_seq is not None:
            self._repo.save_snapshot(pid, batch_seq, symbols, edges)
        return insights


class IngestService:
    def __init__(self, repository: IntelligenceRepository) -> None:
        self._repo = repository
        self._graph = GraphAnalysisService(repository)
        self.last_retired_symbol_ids: list[str] = []

    def apply_structural_batch(
        self,
        *,
        project_id: UUID,
        batch_seq: int,
        merkle_root: str | None,
        index_generation: int,
        status: str,
        deleted_paths: list[str],
        deleted_symbol_ids: list[str],
        renames: list[dict[str, str]],
        files: list[dict[str, Any]],
        symbols: list[dict[str, Any]],
        edges: list[dict[str, Any]],
        source_stream: str = "default",
        chunks: list[dict[str, Any]] | None = None,
        file_sources: dict[str, str] | None = None,
        replace_snapshot: bool = False,
        precise_symbols: list[dict[str, Any]] | None = None,
        precise_occurrences: list[dict[str, Any]] | None = None,
    ) -> tuple[int, int]:
        pid = str(project_id)
        self._repo.ensure_project(pid)
        self.last_retired_symbol_ids = []

        language_by_path = {f["path"]: f.get("language") for f in files}
        source_stream_by_path = {f["path"]: f.get("source_stream") for f in files}
        chunk_rows = chunks
        if chunk_rows is None:
            chunk_rows = build_chunks_for_symbols(
                project_id=pid,
                symbols=symbols,
                language_by_path=language_by_path,
                file_sources=file_sources,
                source_stream_by_path=source_stream_by_path,
            )
            if file_sources:
                for path, source in file_sources.items():
                    lang = language_by_path.get(path)
                    if not is_document_language(lang):
                        continue
                    chunk_rows.extend(
                        build_document_chunks(
                            project_id=pid,
                            path=path,
                            language=lang,
                            source=source,
                            source_stream=source_stream_by_path.get(path) or source_stream,
                        )
                    )

        file_count, symbol_count = self._repo.apply_batch(
            project_id=pid,
            batch_seq=batch_seq,
            merkle_root=merkle_root,
            index_generation=index_generation,
            status=status,
            deleted_paths=deleted_paths,
            deleted_symbol_ids=deleted_symbol_ids,
            renames=renames,
            files=files,
            symbols=symbols,
            edges=edges,
            source_stream=source_stream,
            chunks=chunk_rows,
            replace_snapshot=replace_snapshot,
        )

        if precise_symbols is not None or precise_occurrences is not None:
            self._repo.replace_precise_index(
                project_id=pid,
                index_generation=index_generation,
                precise_symbols=precise_symbols or [],
                precise_occurrences=precise_occurrences or [],
            )

        if deleted_paths or deleted_symbol_ids or replace_snapshot:
            self.last_retired_symbol_ids = self._repo.list_tombstoned_symbol_ids(pid)
            self._repo.hard_delete_tombstones(pid, older_than_days=0)

        logger.info(
            "index.structural_applied",
            project_id=pid,
            batch_seq=batch_seq,
            source_stream=source_stream,
            file_count=file_count,
            symbol_count=symbol_count,
            status=status,
            replace_snapshot=replace_snapshot,
            chunk_count=len(chunk_rows or []),
            precise_symbols=len(precise_symbols or []),
            precise_occurrences=len(precise_occurrences or []),
            retired_symbols=len(self.last_retired_symbol_ids),
        )

        return file_count, symbol_count

    def finalize_structural(self, project_id: UUID) -> None:
        pid = str(project_id)
        self._enrich_cross_file_edges(pid)
        logger.info("index.structural_finalized", project_id=pid)

    async def run_semantic_enrichment(
        self,
        *,
        project_id: UUID,
        batch_seq: int | None = None,
        progress: Callable[..., Awaitable[None]] | None = None,
    ) -> None:
        pid = str(project_id)
        if progress:
            await progress(stage="finalize", delta=1)

        symbols = self._repo.list_active_symbols_detailed(pid)
        await self._maybe_summarize_symbols(project_id, symbols, progress=progress)

        if progress:
            await progress(stage="embeddings", delta=1)
        await self._apply_symbol_vectors(project_id, symbols, [])
        await self._upsert_code_chunk_vectors(
            project_id,
            self._repo.list_active_code_chunks(str(project_id)),
        )

        if progress:
            await progress(stage="graph", delta=1)
        self.run_graph_analysis(project_id, batch_seq=batch_seq)

        from app.work.code_relink import trigger_work_relink_background

        trigger_work_relink_background(project_id)

    async def summarize_symbols_from(
        self,
        *,
        project_id: UUID,
        offset: int = 0,
        progress: Callable[..., Awaitable[None]] | None = None,
    ) -> int:
        symbols = self._repo.list_active_symbols_detailed(str(project_id))
        pending = [
            sym
            for sym in symbols
            if not sym.get("summary")
            and not sym.get("docstring")
            and len(sym.get("signature") or "") >= 80
        ]
        return await self._summarize_symbols_list(
            project_id=project_id,
            pending=pending,
            offset=offset,
            progress=progress,
        )

    async def summarize_symbols_chunk(
        self,
        *,
        project_id: UUID,
        offset: int = 0,
        progress: Callable[..., Awaitable[None]] | None = None,
    ) -> tuple[int, bool]:
        """Summarize one LLM batch. Returns (next_offset, has_more)."""
        from app.config import settings

        symbols = self._repo.list_active_symbols_detailed(str(project_id))
        pending = [
            sym
            for sym in symbols
            if not sym.get("summary")
            and not sym.get("docstring")
            and len(sym.get("signature") or "") >= 80
        ]
        batch_size = max(1, settings.llm_summary_batch_size)
        next_offset = await self._summarize_symbols_list(
            project_id=project_id,
            pending=pending,
            offset=offset,
            limit=batch_size,
            progress=progress,
        )
        return next_offset, next_offset < len(pending)

    async def summarize_symbols_subset(
        self,
        *,
        project_id: UUID,
        symbols: list[dict[str, Any]],
        progress: Callable[..., Awaitable[None]] | None = None,
    ) -> int:
        pending = [
            sym
            for sym in symbols
            if not sym.get("summary")
            and not sym.get("docstring")
            and len(sym.get("signature") or "") >= 80
        ]
        if not pending:
            return 0
        return await self._summarize_symbols_list(
            project_id=project_id,
            pending=pending,
            offset=0,
            limit=len(pending),
            progress=progress,
        )

    async def apply_chunk_contexts_batch(
        self,
        *,
        project_id: UUID,
        file_paths: list[str],
        root_path: str | None = None,
        file_cache: Any | None = None,
    ) -> int:
        """Generate and persist LLM chunk contexts for a batch of files."""
        from app.config import settings
        from app.intelligence.contextual_chunk import FileContentCache, chunk_embed_document

        if not getattr(settings, "contextual_enrichment_enabled", True):
            return 0
        if not file_paths:
            return 0

        gateway = get_enrich_llm_gateway()
        if gateway is None or not gateway.is_configured():
            return 0

        cache = file_cache if file_cache is not None else FileContentCache()
        pid = str(project_id)
        max_file_chars = int(getattr(settings, "contextual_enrichment_max_file_chars", 8000) or 8000)
        batch_chunks = int(getattr(settings, "contextual_enrichment_batch_chunks", 12) or 12)

        async def _one_file(file_path: str) -> int:
            chunks = self._repo.list_chunks_for_file_path(pid, file_path)
            if not chunks:
                return 0
            pending = [
                c
                for c in chunks
                if (c.get("context_status") or "pending") in {"pending", "failed"}
            ]
            if not pending:
                return 0
            if _is_context_enrichment_skippable(file_path):
                self._repo.mark_chunk_context_skipped(
                    pid, [str(c["chunk_id"]) for c in pending]
                )
                return 0
            content_hash = pending[0].get("content_hash") or ""
            file_content = cache.get(
                project_id=pid,
                file_path=file_path,
                content_hash=str(content_hash),
                root_path=root_path,
                chunks=chunks,
                max_chars=max_file_chars,
            )
            updated = 0
            for start in range(0, len(pending), batch_chunks):
                batch = pending[start : start + batch_chunks]
                contexts = await gateway.generate_chunk_contexts_batch(
                    file_path=file_path,
                    file_content=file_content,
                    chunks=batch,
                )
                updates: list[tuple[str, str, str, str]] = []
                for chunk in batch:
                    cid = str(chunk["chunk_id"])
                    ctx = contexts.get(cid)
                    if not ctx:
                        continue
                    enriched = dict(chunk)
                    enriched["model_context"] = ctx
                    fts_text = chunk_embed_document(enriched)
                    ctx_hash = sha256_text(f"{chunk.get('content_hash')}:{ctx}")
                    updates.append((cid, ctx, ctx_hash, fts_text))
                if updates:
                    self._repo.update_chunk_context_batch(pid, updates)
                    updated += len(updates)
                missed = [
                    str(c["chunk_id"])
                    for c in batch
                    if not contexts.get(str(c["chunk_id"]))
                ]
                if missed:
                    self._repo.mark_chunk_context_failed(pid, missed)
                    logger.info(
                        "index.enrich.context_batch_partial",
                        project_id=pid,
                        file_path=file_path,
                        batch=len(batch),
                        stored=len(updates),
                        failed=len(missed),
                    )
            return updated

        parallel = max(1, int(getattr(settings, "contextual_enrichment_parallel_files", 1) or 1))
        if parallel <= 1 or len(file_paths) <= 1:
            total = 0
            for file_path in file_paths:
                total += await _one_file(file_path)
            return total
        results = await asyncio.gather(*[_one_file(fp) for fp in file_paths])
        return sum(results)

    async def apply_embeddings_chunk(
        self,
        *,
        project_id: UUID,
        symbols: list[dict[str, Any]],
    ) -> None:
        """Embed a symbol batch only — code chunks are a separate enrichment step."""
        await self._apply_symbol_vectors(project_id, symbols, [])

    async def apply_code_chunk_embeddings(
        self,
        *,
        project_id: UUID,
        offset: int = 0,
        limit: int | None = None,
    ) -> tuple[int, bool]:
        """Embed one batch of AST code chunks. Returns (next_offset, has_more)."""
        from app.config import settings

        chunks = self._repo.list_active_code_chunks(str(project_id))
        total = len(chunks)
        if total == 0:
            return 0, False
        batch_size = max(1, limit or settings.enrich_embedding_chunk_size)
        start = max(0, offset)
        if start >= total:
            return total, False
        end = min(total, start + batch_size)
        await self._upsert_code_chunk_vectors(project_id, chunks[start:end])
        next_offset = end
        return next_offset, next_offset < total

    async def apply_chunk_embeddings_subset(
        self,
        *,
        project_id: UUID,
        chunks: list[dict[str, Any]],
    ) -> None:
        if not chunks:
            return
        await self._upsert_code_chunk_vectors(project_id, chunks)

    def run_graph_analysis(self, project_id: UUID, *, batch_seq: int | None = None) -> None:
        pid = str(project_id)
        try:
            self._graph.analyze_project(project_id, batch_seq=batch_seq)
        except Exception as exc:
            logger.warning("graph.analysis_failed", project_id=pid, error=str(exc))

    async def delete_vectors_for_paths(
        self,
        *,
        project_id: UUID,
        deleted_paths: list[str],
        deleted_symbol_ids: list[str],
    ) -> None:
        if deleted_symbol_ids:
            await self._delete_vectors(deleted_symbol_ids)
        if deleted_paths:
            tombstoned = self._repo.list_symbol_ids_for_paths(str(project_id), deleted_paths)
            if tombstoned:
                await self._delete_vectors(tombstoned)
            chunk_ids = self._repo.list_chunk_ids_for_paths(str(project_id), deleted_paths)
            if chunk_ids:
                await self._delete_chunk_vectors(chunk_ids)

    async def apply_batch(
        self,
        *,
        project_id: UUID,
        batch_seq: int,
        merkle_root: str | None,
        index_generation: int,
        status: str,
        deleted_paths: list[str],
        deleted_symbol_ids: list[str],
        renames: list[dict[str, str]],
        files: list[dict[str, Any]],
        symbols: list[dict[str, Any]],
        edges: list[dict[str, Any]],
        vectors: list[dict[str, Any]],
        source_stream: str = "default",
    ) -> tuple[int, int]:
        file_count, symbol_count = self.apply_structural_batch(
            project_id=project_id,
            batch_seq=batch_seq,
            merkle_root=merkle_root,
            index_generation=index_generation,
            status=status,
            deleted_paths=deleted_paths,
            deleted_symbol_ids=deleted_symbol_ids,
            renames=renames,
            files=files,
            symbols=symbols,
            edges=edges,
            source_stream=source_stream,
            replace_snapshot=status
            in {IndexStatus.READY_STRUCTURAL.value, IndexStatus.READY_SEMANTIC.value}
            and source_stream in {"github", "local"},
        )

        await self._apply_symbol_vectors(project_id, symbols, vectors)
        if status == IndexStatus.READY_SEMANTIC.value:
            await self._upsert_code_chunk_vectors(
                project_id,
                self._repo.list_active_code_chunks(str(project_id)),
            )
        if deleted_symbol_ids:
            await self._delete_vectors(deleted_symbol_ids)
        if deleted_paths:
            tombstoned = self._repo.list_symbol_ids_for_paths(str(project_id), deleted_paths)
            if tombstoned:
                await self._delete_vectors(tombstoned)
        await self._maybe_summarize_symbols(project_id, symbols)

        if status in {IndexStatus.READY_STRUCTURAL, IndexStatus.READY_SEMANTIC}:
            self._enrich_cross_file_edges(str(project_id))
            try:
                self._graph.analyze_project(project_id, batch_seq=batch_seq)
            except Exception as exc:
                logger.warning("graph.analysis_failed", project_id=str(project_id), error=str(exc))

        if status == IndexStatus.READY_SEMANTIC.value:
            from app.work.code_relink import trigger_work_relink_background

            trigger_work_relink_background(project_id)

        logger.info(
            "index.batch_applied",
            project_id=str(project_id),
            batch_seq=batch_seq,
            source_stream=source_stream,
            file_count=file_count,
            symbol_count=symbol_count,
            status=status,
        )

        return file_count, symbol_count

    async def _delete_vectors(self, symbol_ids: list[str]) -> None:
        vector_store = get_vector_store()
        if vector_store is None or not symbol_ids:
            return
        vector_store.delete_by_symbol_ids([qdrant_point_id(sid) for sid in symbol_ids])

    async def _delete_chunk_vectors(self, chunk_ids: list[str]) -> None:
        vector_store = get_vector_store()
        if vector_store is None or not chunk_ids:
            return
        vector_store.delete_by_symbol_ids(
            [qdrant_point_id(f"chunk:{chunk_id}") for chunk_id in chunk_ids]
        )

    def reconcile_vector_integrity(self, project_id: UUID) -> int:
        vector_store = get_vector_store()
        if vector_store is None:
            return 0
        pid = str(project_id)
        symbol_ids = self._repo.list_ready_symbol_ids(pid)
        symbol_points = [qdrant_point_id(sid) for sid in symbol_ids]
        missing_symbol_points = vector_store.find_missing_points(symbol_points)
        missing_symbol_ids = [
            symbol_ids[idx]
            for idx, point_id in enumerate(symbol_points)
            if point_id in set(missing_symbol_points)
        ]
        if missing_symbol_ids:
            self._repo.mark_symbol_vectors_pending(pid, missing_symbol_ids)

        chunk_ids = self._repo.list_ready_chunk_ids(pid)
        chunk_points = [qdrant_point_id(f"chunk:{chunk_id}") for chunk_id in chunk_ids]
        missing_chunk_points = vector_store.find_missing_points(chunk_points)
        missing_chunk_ids = [
            chunk_ids[idx]
            for idx, point_id in enumerate(chunk_points)
            if point_id in set(missing_chunk_points)
        ]
        if missing_chunk_ids:
            self._repo.mark_chunk_vectors_pending(pid, missing_chunk_ids)
        return len(missing_symbol_ids) + len(missing_chunk_ids)

    async def _apply_vectors(
        self,
        project_id: UUID,
        symbols: list[dict[str, Any]],
        vectors: list[dict[str, Any]],
        *,
        include_code_chunks: bool = True,
    ) -> None:
        """Legacy helper: symbols then (optionally) all code chunks once."""
        await self._apply_symbol_vectors(project_id, symbols, vectors)
        if include_code_chunks:
            await self._upsert_code_chunk_vectors(
                project_id,
                self._repo.list_active_code_chunks(str(project_id)),
            )

    async def _apply_symbol_vectors(
        self,
        project_id: UUID,
        symbols: list[dict[str, Any]],
        vectors: list[dict[str, Any]],
    ) -> None:
        vector_store = get_vector_store()
        if not symbols:
            return
        if vector_store is None:
            self._repo.update_symbol_vector_states(
                str(project_id),
                [
                    (
                        sym["symbol_id"],
                        sha256_text(
                            build_embed_text(
                                qualified_name=sym["qualified_name"],
                                signature=sym.get("signature"),
                                docstring=sym.get("docstring"),
                                summary=sym.get("summary"),
                                file_path=sym.get("file_path"),
                                body_snippet=sym.get("body_snippet"),
                            )
                        ),
                        "unavailable",
                    )
                    for sym in symbols
                ],
            )
            return

        vector_by_symbol = {v["symbol_id"]: v["vector"] for v in vectors if v.get("vector")}

        pending: list[tuple[str, list[float], dict[str, Any]]] = []
        missing_texts: list[str] = []
        missing_meta: list[dict[str, Any]] = []
        missing_hashes: list[str] = []
        cache_entries: list[tuple[str, str, list[float]]] = []
        ready_states: list[tuple[str, str]] = []
        model_name = get_effective_embed_model()

        for sym in symbols:
            sid = sym["symbol_id"]
            vector = vector_by_symbol.get(sid)
            text = build_embed_text(
                qualified_name=sym["qualified_name"],
                signature=sym.get("signature"),
                docstring=sym.get("docstring"),
                summary=sym.get("summary"),
                file_path=sym.get("file_path"),
                body_snippet=sym.get("body_snippet"),
            )
            embed_hash = sha256_text(text)
            if vector is None:
                missing_texts.append(text)
                missing_meta.append(sym)
                missing_hashes.append(embed_hash)
                continue
            pending.append(
                (
                    qdrant_point_id(sid),
                    vector,
                    {
                        "doc_type": "code_symbol",
                        "symbol_id": sid,
                        "qualified_name": sym["qualified_name"],
                        "file_path": sym["file_path"],
                    },
                )
            )
            ready_states.append((sid, embed_hash))

        cached_vectors = self._repo.get_embedding_cache(missing_hashes, model=model_name)
        if cached_vectors:
            remaining_texts: list[str] = []
            remaining_meta: list[dict[str, Any]] = []
            remaining_hashes: list[str] = []
            for sym, text, embed_hash in zip(missing_meta, missing_texts, missing_hashes, strict=True):
                vector = cached_vectors.get(embed_hash)
                if vector is None:
                    remaining_texts.append(text)
                    remaining_meta.append(sym)
                    remaining_hashes.append(embed_hash)
                    continue
                sid = sym["symbol_id"]
                pending.append(
                    (
                        qdrant_point_id(sid),
                        vector,
                        {
                            "doc_type": "code_symbol",
                            "symbol_id": sid,
                            "qualified_name": sym["qualified_name"],
                            "file_path": sym["file_path"],
                            "start_line": sym.get("start_line"),
                            "end_line": sym.get("end_line"),
                        },
                    )
                )
                ready_states.append((sid, embed_hash))
            missing_texts = remaining_texts
            missing_meta = remaining_meta
            missing_hashes = remaining_hashes

        if missing_texts:
            try:
                generated = await embed_texts_async(missing_texts)
            except EmbeddingUnavailable:
                self._repo.update_symbol_vector_states(
                    str(project_id),
                    [(sym["symbol_id"], embed_hash, "unavailable") for sym, embed_hash in zip(missing_meta, missing_hashes, strict=True)],
                )
                return
            for sym, vector, embed_hash in zip(
                missing_meta, generated, missing_hashes, strict=True
            ):
                sid = sym["symbol_id"]
                pending.append(
                    (
                        qdrant_point_id(sid),
                        vector,
                        {
                            "doc_type": "code_symbol",
                            "symbol_id": sid,
                            "qualified_name": sym["qualified_name"],
                            "file_path": sym["file_path"],
                            "start_line": sym.get("start_line"),
                            "end_line": sym.get("end_line"),
                        },
                    )
                )
                cache_entries.append((embed_hash, model_name, vector))
                ready_states.append((sid, embed_hash))

        if pending:
            vector_store.upsert_vectors(project_id=project_id, points=pending)
            current_symbols = {
                sym["symbol_id"]: sym
                for sym in self._repo.list_symbols_by_ids(
                    str(project_id), [sid for sid, _ in ready_states]
                )
            }
            confirmed_states: list[tuple[str, str, str]] = []
            for sid, embed_hash in ready_states:
                current = current_symbols.get(sid)
                if current is None:
                    continue
                current_hash = sha256_text(
                    build_embed_text(
                        qualified_name=current["qualified_name"],
                        signature=current.get("signature"),
                        docstring=current.get("docstring"),
                        summary=current.get("summary"),
                        file_path=current.get("file_path"),
                        body_snippet=current.get("body_snippet"),
                    )
                )
                if current_hash == embed_hash:
                    confirmed_states.append((sid, embed_hash, "ready"))
            self._repo.update_symbol_vector_states(
                str(project_id),
                confirmed_states,
            )
            logger.info(
                "index.embeddings.symbols_upserted",
                project_id=str(project_id),
                count=len(pending),
            )
        if cache_entries:
            self._repo.set_embedding_cache(cache_entries)

    async def _upsert_code_chunk_vectors(
        self,
        project_id: UUID,
        chunks: list[dict[str, Any]],
    ) -> None:
        vector_store = get_vector_store()
        if not chunks:
            return
        if vector_store is None:
            self._repo.update_chunk_vector_states(
                str(project_id),
                [
                    (chunk["chunk_id"], sha256_text(chunk["text"]), "unavailable")
                    for chunk in chunks
                ],
            )
            return

        model_name = get_effective_embed_model()
        chunk_texts: list[str] = []
        chunk_hashes: list[str] = []
        chunks_to_embed: list[dict[str, Any]] = []
        from app.intelligence.contextual_chunk import chunk_embed_document

        for chunk in chunks:
            text = chunk_embed_document(chunk)
            embed_hash = sha256_text(text)
            if (
                chunk.get("embed_text_hash") == embed_hash
                and chunk.get("vector_status") == "ready"
            ):
                continue
            chunks_to_embed.append(chunk)
            chunk_texts.append(text)
            chunk_hashes.append(embed_hash)

        if not chunks_to_embed:
            return

        cached_vectors = self._repo.get_embedding_cache(chunk_hashes, model=model_name)
        chunk_vectors: list[list[float] | None] = []
        missing_texts: list[str] = []
        missing_hashes: list[str] = []
        for text, embed_hash in zip(chunk_texts, chunk_hashes, strict=True):
            vector = cached_vectors.get(embed_hash)
            if vector is None:
                chunk_vectors.append(None)
                missing_texts.append(text)
                missing_hashes.append(embed_hash)
            else:
                chunk_vectors.append(vector)

        if missing_texts:
            try:
                generated = await embed_texts_async(missing_texts)
            except EmbeddingUnavailable:
                self._repo.update_chunk_vector_states(
                    str(project_id),
                    [
                        (chunk["chunk_id"], embed_hash, "unavailable")
                        for chunk, embed_hash in zip(chunks_to_embed, chunk_hashes, strict=True)
                    ],
                )
                return
            gen_iter = iter(generated)
            cache_entries: list[tuple[str, str, list[float]]] = []
            for idx, vector in enumerate(chunk_vectors):
                if vector is not None:
                    continue
                embed_hash = missing_hashes.pop(0)
                fresh = next(gen_iter)
                chunk_vectors[idx] = fresh
                cache_entries.append((embed_hash, model_name, fresh))
            if cache_entries:
                self._repo.set_embedding_cache(cache_entries)
        chunk_points: list[tuple[str, list[float], dict[str, Any]]] = []
        for chunk, vector, embed_hash in zip(chunks_to_embed, chunk_vectors, chunk_hashes, strict=True):
            if vector is None:
                continue
            chunk_points.append(
                (
                    qdrant_point_id(f"chunk:{chunk['chunk_id']}"),
                    vector,
                    {
                        "doc_type": "code_chunk",
                        "chunk_id": chunk["chunk_id"],
                        "symbol_id": chunk.get("symbol_id"),
                        "qualified_name": None,
                        "file_path": chunk["file_path"],
                        "start_line": chunk.get("start_line"),
                        "end_line": chunk.get("end_line"),
                    },
                )
            )
        vector_store.upsert_vectors(project_id=project_id, points=chunk_points)
        self._repo.update_chunk_vector_states(
            str(project_id),
            [
                (chunk["chunk_id"], embed_hash, "ready")
                for chunk, embed_hash in zip(chunks_to_embed, chunk_hashes, strict=True)
            ],
        )
        logger.info(
            "index.embeddings.chunks_upserted",
            project_id=str(project_id),
            count=len(chunk_points),
        )

    async def _summarize_symbols_list(
        self,
        project_id: UUID,
        pending: list[dict[str, Any]],
        *,
        offset: int = 0,
        limit: int | None = None,
        progress: Callable[..., Awaitable[None]] | None = None,
    ) -> int:
        from app.config import settings

        gateway = get_enrich_llm_gateway()
        pid = str(project_id)
        if not pending:
            return offset

        if progress:
            await progress(stage="summaries")

        batch_size = max(1, settings.llm_summary_batch_size)
        start = max(0, offset)
        end = len(pending) if limit is None else min(len(pending), start + max(1, limit))
        if not gateway.is_configured():
            for sym in pending[start:end]:
                self._repo.update_symbol_summary_status(
                    pid, sym["symbol_id"], "skipped"
                )
            return end
        for cursor in range(start, end, batch_size):
            batch = pending[cursor : cursor + batch_size]
            summary_hashes = {}
            for sym in batch:
                summary_hashes[sym["symbol_id"]] = sha256_text(
                    f"summary-v2|{settings.llm_model}|"
                    f"{sym['qualified_name']}|{sym.get('signature') or ''}"
                )

            cache = self._repo.get_summary_cache(list(summary_hashes.values()))
            cached_entries: list[tuple[str, str]] = []
            for sym in batch:
                cache_hit = cache.get(summary_hashes[sym["symbol_id"]])
                if cache_hit:
                    sym["summary"] = cache_hit
                    self._repo.update_symbol_summary(pid, sym["symbol_id"], cache_hit)

            items = []
            for sym in batch:
                if sym.get("summary"):
                    continue
                items.append(
                    {
                        "symbol_id": sym["symbol_id"],
                        "qualified_name": sym["qualified_name"],
                        "signature": sym.get("signature") or "",
                        "docstring": sym.get("docstring"),
                    }
                )

            def _apply_summary(sym: dict[str, Any], summary: str) -> None:
                sym["summary"] = summary
                self._repo.update_symbol_summary(pid, sym["symbol_id"], summary)
                cached_entries.append((summary_hashes[sym["symbol_id"]], summary))

            if items:
                summaries = await gateway.summarize_symbols_batch(items)
                if summaries:
                    for sym in batch:
                        if sym.get("summary"):
                            continue
                        summary = summaries.get(sym["symbol_id"])
                        if summary:
                            _apply_summary(sym, summary)
                else:
                    logger.warning(
                        "llm.summary_batch_empty",
                        project_id=pid,
                        batch_size=len(items),
                        offset=cursor,
                    )

                # Quality-preserving backstop: fill any omitted IDs one-by-one.
                unresolved_syms = [
                    sym for sym in batch if not sym.get("summary")
                ]
                if unresolved_syms:
                    logger.info(
                        "llm.summary_single_fill",
                        project_id=pid,
                        count=len(unresolved_syms),
                    )
                    for sym in unresolved_syms:
                        summary = await gateway.summarize_symbol(
                            qualified_name=sym["qualified_name"],
                            signature=sym.get("signature") or "",
                            docstring=sym.get("docstring"),
                        )
                        if summary:
                            _apply_summary(sym, summary)

            if cached_entries:
                self._repo.set_summary_cache(cached_entries)
            unresolved = [sym["symbol_id"] for sym in batch if not sym.get("summary")]
            if unresolved:
                raise RuntimeError(
                    f"LLM summary incomplete after single-fill for {len(unresolved)} symbol(s)"
                )

            offset = cursor + len(batch)
            if progress:
                await progress(delta=len(batch), offset=offset)

        return offset

    async def _maybe_summarize_symbols(
        self,
        project_id: UUID,
        symbols: list[dict[str, Any]],
        *,
        progress: Callable[..., Awaitable[None]] | None = None,
    ) -> None:
        pending = [
            sym
            for sym in symbols
            if not sym.get("summary")
            and not sym.get("docstring")
            and len(sym.get("signature") or "") >= 80
        ]
        await self._summarize_symbols_list(
            project_id=project_id,
            pending=pending,
            offset=0,
            progress=progress,
        )

    def _enrich_cross_file_edges(self, project_id: str) -> None:
        symbols = self._repo.list_active_symbols_detailed(project_id)
        if not symbols:
            return
        symbols_by_file: dict[str, list[dict[str, Any]]] = {}
        for sym in symbols:
            symbols_by_file.setdefault(sym["file_path"], []).append(sym)

        import_edges = self._repo.list_import_edges(project_id)
        imports_by_file: dict[str, list[str]] = {}
        for edge in import_edges:
            file_path = edge.get("file_path")
            imp = edge.get("to_qualified_name")
            if file_path and imp:
                imports_by_file.setdefault(file_path, []).append(imp)

        cross = build_cross_file_edges(
            project_id=project_id,
            symbols_by_file=symbols_by_file,
            imports_by_file=imports_by_file,
        )
        if cross:
            self._repo.upsert_edges(project_id, cross)
            self._repo.resolve_edges(project_id)


MANIFEST_FILENAMES: tuple[str, ...] = (
    "package.json",
    "requirements.txt",
    "pyproject.toml",
    "setup.py",
    "Pipfile",
    "go.mod",
    "Cargo.toml",
    "pom.xml",
    "build.gradle",
    "Gemfile",
    "composer.json",
    "Dockerfile",
    "docker-compose.yml",
    "tsconfig.json",
    "vite.config.ts",
    "next.config.js",
    "README.md",
    "CONTRIBUTING.md",
    "CONTRIBUTING.rst",
    "CONTRIBUTING.txt",
    "tox.ini",
    "Makefile",
)

_MANIFEST_PRIORITY: tuple[frozenset[str], ...] = (
    frozenset({
        "contributing.md", "contributing.rst", "contributing.txt", "tox.ini", "makefile",
        "setup.py", "pyproject.toml", "package.json", "requirements.txt", "pipfile",
        "go.mod", "cargo.toml", "pom.xml", "build.gradle", "gemfile", "composer.json",
    }),
    frozenset({"readme.md"}),
    frozenset({"dockerfile", "docker-compose.yml"}),
    frozenset({"tsconfig.json", "vite.config.ts", "next.config.js"}),
)

_MANIFEST_KEYWORDS: dict[str, tuple[str, ...]] = {
    "contributing.md": ("test", "run", "build", "install", "setup", "develop", "contribut"),
    "contributing.rst": ("test", "run", "build", "install", "setup", "develop", "contribut"),
    "contributing.txt": ("test", "run", "build", "install", "setup", "develop", "contribut"),
    "tox.ini": ("test",),
    "makefile": ("test", "run", "build"),
}

_DEV_TOOLING_DIRS = frozenset({"scripts", "tools", "dev", "bin"})
_DEV_TOOLING_QUERY_HINTS = ("test", "run", "build", "install", "setup")

_PRIMARY_REQUIREMENTS_NAMES = frozenset({
    "default", "base", "main", "prod", "production", "common", "install",
})


def _overlay_wins_merge(
    parent_hits: list[dict[str, Any]],
    overlay_hits: list[dict[str, Any]],
    extra_parent: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    overlay_paths = {
        str(h.get("file_path") or "")
        for h in overlay_hits
        if h.get("file_path")
    }
    kept_parent = [
        h for h in parent_hits if str(h.get("file_path") or "") not in overlay_paths
    ]
    seen = {
        str(h.get("hit_id") or h.get("symbol_id") or h.get("chunk_id") or "")
        for h in overlay_hits + kept_parent
    }
    extras: list[dict[str, Any]] = []
    for h in extra_parent or []:
        path = str(h.get("file_path") or "")
        if path in overlay_paths:
            continue
        key = str(h.get("hit_id") or h.get("symbol_id") or h.get("chunk_id") or "")
        if key and key in seen:
            continue
        seen.add(key)
        extras.append(h)
    return overlay_hits + extras + kept_parent


def _overlay_wins_paths(parent_paths: list[str], overlay_paths: list[str]) -> list[str]:
    overlay_kept = [p for p in overlay_paths if p]
    overlay_set = set(overlay_kept)
    return overlay_kept + [p for p in parent_paths if p and p not in overlay_set]


class QueryService:
    def __init__(self, repository: IntelligenceRepository) -> None:
        self._repo = repository
        self._graph = GraphAnalysisService(repository)

    def get_status(self, project_id: UUID) -> dict[str, Any] | None:
        status = self._repo.get_project_index(str(project_id))
        if status is None:
            return None
        status["manifests"] = self._repo.list_latest_manifests(str(project_id))
        status["published_manifest"] = self._repo.get_published_manifest(str(project_id))
        return status

    def reconcile_integrity(self, project_id: UUID) -> dict[str, Any]:
        from app.intelligence.integrity_reconciler import reconcile_index_integrity

        report = reconcile_index_integrity(self._repo, str(project_id))
        ingest = IngestService(self._repo)
        missing_vectors = ingest.reconcile_vector_integrity(project_id)
        report["missing_vectors"] = missing_vectors
        if missing_vectors:
            report["ok"] = False
            report["issue_count"] = int(report.get("issue_count") or 0) + 1
            issues = list(report.get("issues") or [])
            issues.append({"code": "missing_vectors", "count": missing_vectors})
            report["issues"] = issues
        return report

    def pack_context(
        self,
        project_id: UUID,
        query: str,
        hits: list[dict[str, Any]],
        *,
        token_budget: int | None = None,
        definition_hits: list[dict[str, Any]] | None = None,
        grounded_entities: list[str] | None = None,
        uncovered_entities: list[str] | None = None,
    ) -> dict[str, Any]:
        from app.intelligence.context_packer import pack_evidence_context
        from app.intelligence.query_planner import plan_retrieval

        plan = plan_retrieval(query)
        repo_map = None
        if plan.run_map:
            repo_map = self.get_repo_map(project_id, query=query)
        return pack_evidence_context(
            query=query,
            hits=hits,
            repo_map=repo_map,
            query_class=plan.classification.query_class.value,
            token_budget=token_budget or plan.pack_token_budget,
            definition_hits=definition_hits,
            grounded_entities=grounded_entities,
            uncovered_entities=uncovered_entities,
        )

    def get_language_capabilities(self, project_id: UUID) -> dict[str, Any]:
        from app.intelligence.language_capabilities import project_language_capabilities

        pid = str(project_id)
        payload = project_language_capabilities(
            file_rows=self._repo.list_files(pid),
            symbol_rows=self._repo.list_active_symbols(pid),
        )
        payload["precise"] = self._repo.count_precise_coverage(pid)
        return payload

    def get_insights(self, project_id: UUID) -> dict[str, Any]:
        stored = self._repo.get_insights(str(project_id))
        if stored:
            return stored
        return self._graph.analyze_project(project_id)

    def get_communities(self, project_id: UUID) -> list[dict[str, Any]]:
        insights = self.get_insights(project_id)
        return insights.get("communities", [])

    def get_graph_diff(self, project_id: UUID) -> dict[str, Any] | None:
        insights = self.get_insights(project_id)
        return insights.get("graph_diff")

    def get_repo_map(
        self,
        project_id: UUID,
        *,
        query: str | None = None,
        seed_paths: list[str] | None = None,
        limit_files: int = 20,
        limit_symbols: int = 40,
    ) -> dict[str, Any]:
        from app.intelligence.query_classify import classify_query

        pid = str(project_id)
        symbols = self._repo.list_active_symbols_detailed(pid)
        edges = self._repo.list_active_edges(pid)
        identifiers: list[str] = []
        paths = list(seed_paths or [])
        if query:
            classification = classify_query(query)
            identifiers = list(classification.identifiers)
            paths.extend(classification.paths)
        return build_repo_map(
            symbols,
            edges,
            seed_paths=paths,
            query_identifiers=identifiers,
            limit_files=limit_files,
            limit_symbols=limit_symbols,
        )

    def get_context(
        self,
        project_id: UUID,
        symbol_id_value: str,
        hops: int = 2,
        *,
        overlay_project_id: UUID | None = None,
    ) -> dict[str, Any]:
        if overlay_project_id is not None:
            ctx = self._repo.get_symbol_context(
                str(overlay_project_id), symbol_id_value, hops=hops
            )
            if ctx.get("symbol"):
                return ctx
        return self._repo.get_symbol_context(str(project_id), symbol_id_value, hops=hops)

    def resolve_symbol(
        self,
        project_id: UUID,
        path: str,
        line: int,
        *,
        overlay_project_id: UUID | None = None,
    ) -> dict[str, Any] | None:
        if overlay_project_id is not None:
            row = self._repo.resolve_symbol_at_line(str(overlay_project_id), path, line)
            if row is not None:
                return row
        return self._repo.resolve_symbol_at_line(str(project_id), path, line)

    async def search(
        self,
        project_id: UUID,
        query: str,
        *,
        overlay_project_id: UUID | None = None,
        limit: int = 20,
        mode: str = "hybrid",
        disabled_channels: set[str] | None = None,
        channel_weights: dict[str, float] | None = None,
    ) -> list[dict[str, Any]]:
        if overlay_project_id is not None:
            return await self._search_with_overlay(
                project_id,
                overlay_project_id,
                query,
                limit=limit,
                mode=mode,
                disabled_channels=disabled_channels,
                channel_weights=channel_weights,
            )
        return await self._search_single(
            project_id,
            query,
            limit=limit,
            mode=mode,
            disabled_channels=disabled_channels,
            channel_weights=channel_weights,
        )

    async def _search_with_overlay(
        self,
        project_id: UUID,
        overlay_project_id: UUID,
        query: str,
        *,
        limit: int,
        mode: str,
        disabled_channels: set[str] | None,
        channel_weights: dict[str, float] | None,
    ) -> list[dict[str, Any]]:
        from app.intelligence.retrieval import expand_graph_neighbors

        parent_hits = await self._search_single(
            project_id,
            query,
            limit=limit,
            mode=mode,
            disabled_channels=disabled_channels,
            channel_weights=channel_weights,
        )
        overlay_disabled = set(disabled_channels or set())
        overlay_disabled.add("exact_code")
        overlay_hits = await self._search_single(
            overlay_project_id,
            query,
            limit=limit,
            mode=mode,
            disabled_channels=overlay_disabled,
            channel_weights=channel_weights,
        )
        overlay_seeds = [h for h in overlay_hits if h.get("symbol_id")][:12]
        extra: list[dict[str, Any]] = []
        if overlay_seeds:
            neighbor_map = self._repo.list_neighbor_symbols_union(
                [str(project_id), str(overlay_project_id)],
                [str(r["symbol_id"]) for r in overlay_seeds if r.get("symbol_id")],
                limit_per=4,
            )
            extra = expand_graph_neighbors(overlay_seeds, neighbor_map=neighbor_map)
        merged = _overlay_wins_merge(parent_hits, overlay_hits, extra)
        from app.intelligence.query_planner import plan_retrieval
        from app.intelligence.retrieval import diversify_hits, feature_rerank, hierarchical_boost

        plan = plan_retrieval(
            query,
            mode=mode,
            disabled_channels=disabled_channels,
            channel_weights=channel_weights,
        )
        preferred_paths = {
            str(h.get("file_path") or "")
            for h in overlay_hits
            if h.get("file_path")
        }
        fused = hierarchical_boost(merged, preferred_paths=preferred_paths)
        fused = feature_rerank(fused, query=query, classification=plan.classification)
        return diversify_hits(fused, limit=limit)[:limit]

    async def _search_single(
        self,
        project_id: UUID,
        query: str,
        *,
        limit: int = 20,
        mode: str = "hybrid",
        disabled_channels: set[str] | None = None,
        channel_weights: dict[str, float] | None = None,
    ) -> list[dict[str, Any]]:
        from app.intelligence.iterative_retrieval import (
            build_expansion_queries,
            merge_iterative_hits,
            should_iterate,
        )
        from app.intelligence.query_planner import plan_retrieval
        from app.intelligence.retrieval import (
            adaptive_channel_weights,
            diversify_hits,
            expand_graph_neighbors,
            feature_rerank,
            hierarchical_boost,
            weighted_rrf_merge,
        )

        from app.config import settings
        from app.intelligence.query_literals import extract_query_literals
        from app.intelligence.query_parser import apply_constraints, parse_query_constraints

        pid = str(project_id)
        published_generation: int | None = None
        if getattr(settings, "retrieval_require_published", False):
            published = self._repo.get_published_manifest(pid)
            if not published:
                logger.info("search.unpublished_index_skipped", project_id=pid)
                return []
            try:
                published_generation = int(published.get("index_generation") or 0)
            except (TypeError, ValueError):
                published_generation = None
        plan = plan_retrieval(
            query,
            mode=mode,
            disabled_channels=disabled_channels,
            channel_weights=channel_weights,
        )
        classification = plan.classification

        constraints = parse_query_constraints(query)
        corpus_idf: dict[str, float] | None = None
        if settings.corpus_idf_enabled:
            try:
                # Never compute IDF on the request path — index workers refresh it.
                loaded = self._repo.get_project_idf(pid) or {}
                corpus_idf = loaded or None
            except Exception:
                corpus_idf = None

        select_limit = max(limit, 1)
        gen_limit = max(settings.retrieval_gen_limit, select_limit * 8, 80)
        dense_limit = max(settings.retrieval_dense_gen_limit, select_limit * 4)
        graph_limit = max(settings.retrieval_graph_gen_limit, select_limit * 3)
        channel_limit = gen_limit
        pin_slots = settings.retrieval_literal_pin_slots
        literals = extract_query_literals(query)
        pin_terms = literals.pin_terms()
        disabled = {c.lower() for c in (disabled_channels or set())}
        if "bm25" in disabled:
            disabled.add("sparse")
        if "sparse" in disabled:
            disabled.add("bm25")

        exact_rows = []
        if "exact" not in disabled:
            exact_rows = self._repo.search_exact_identifiers(
                pid, list(classification.identifiers), limit=channel_limit
            )
        zoekt_rows: list[dict[str, Any]] = []
        literal_pin_rows: list[dict[str, Any]] = []
        zoekt_client = get_zoekt_client()
        if plan.run_zoekt and zoekt_client is not None:
            try:
                legacy = load_zoekt_legacy_basenames(pid)
                repo_filters = zoekt_repo_filter_candidates(pid, extra_names=legacy)
                root_name = legacy[0] if legacy else None

                async def _zoekt_with_fallbacks(
                    search_coro_factory,
                ) -> list[Any]:
                    for repo_filter in repo_filters:
                        matches = await search_coro_factory(repo_filter)
                        if matches:
                            return matches
                    return []

                zoekt_matches = await _zoekt_with_fallbacks(
                    lambda rf: zoekt_client.search(
                        query, limit=channel_limit, repo_filter=rf
                    )
                )
                if pin_terms and hasattr(zoekt_client, "search_literals"):
                    literal_matches = await _zoekt_with_fallbacks(
                        lambda rf: zoekt_client.search_literals(
                            pin_terms,
                            limit=max(pin_slots * 4, 16),
                            repo_filter=rf,
                        )
                    )
                else:
                    literal_matches = []
            except Exception as exc:  # pragma: no cover - best-effort safeguard
                logger.warning("zoekt.search_error", error=str(exc))
                zoekt_matches = []
                literal_matches = []
                root_name = None

            def _ingest_zoekt(matches: list[Any], *, pin: bool) -> None:
                from app.intelligence.path_normalize import preferred_repo_relative_path

                seen_local: set[str] = set()
                target = literal_pin_rows if pin else zoekt_rows
                for match in matches:
                    norm_path = preferred_repo_relative_path(
                        match.file_path, project_root_name=root_name
                    )
                    row = self._repo.resolve_symbol_at_line(
                        pid,
                        match.file_path,
                        match.line,
                        project_root_name=root_name,
                    )
                    if row:
                        symbol_id_value = row.get("symbol_id")
                        hit_key = symbol_id_value or f"zoekt:{match.file_path}:{match.line}"
                        if hit_key in seen_local:
                            continue
                        seen_local.add(hit_key)
                        row = dict(row)
                        row["score"] = match.score + (2.0 if pin else 0.0)
                        row["zoekt_preview"] = match.preview
                        if match.preview and not row.get("chunk_text"):
                            row["chunk_text"] = match.preview
                            row["chunk_kind"] = "zoekt_match"
                            row["chunk_start_line"] = match.line
                            row["chunk_end_line"] = match.line
                        if pin:
                            row["match_channels"] = ["exact_code", "literal_pin"]
                            row["hit_id"] = f"pin:{hit_key}"
                        target.append(row)
                    else:
                        hit_key = f"zoekt:{match.file_path}:{match.line}"
                        if hit_key in seen_local:
                            continue
                        seen_local.add(hit_key)
                        row = {
                            "hit_id": hit_key if not pin else f"pin:{hit_key}",
                            "file_path": norm_path or match.file_path,
                            "start_line": match.line,
                            "end_line": match.line,
                            "score": match.score + (2.0 if pin else 0.0),
                            "zoekt_preview": match.preview,
                            "chunk_text": match.preview,
                            "chunk_kind": "zoekt_match",
                            "chunk_start_line": match.line,
                            "chunk_end_line": match.line,
                        }
                        if pin:
                            row["match_channels"] = ["exact_code", "literal_pin"]
                        target.append(row)
                    if len(target) >= (pin_slots * 3 if pin else channel_limit):
                        break

            _ingest_zoekt(zoekt_matches, pin=False)
            _ingest_zoekt(literal_matches, pin=True)

        # FTS/exact fallback for literal pins when Zoekt is off or empty.
        if pin_terms and len(literal_pin_rows) < pin_slots:
            for term in pin_terms:
                for row in self._repo.search_exact_identifiers(pid, [term], limit=4):
                    hit = dict(row)
                    hit["score"] = float(hit.get("score") or 0.0) + 1.5
                    hit["match_channels"] = sorted(
                        set(hit.get("match_channels") or []) | {"exact", "literal_pin"}
                    )
                    hit["hit_id"] = hit.get("hit_id") or f"pin:exact:{hit.get('symbol_id')}"
                    literal_pin_rows.append(hit)
                for row in self._repo.search_chunks_fts(pid, term, limit=4):
                    hit = dict(row)
                    hit["score"] = float(hit.get("score") or 0.0) + 1.25
                    hit["match_channels"] = sorted(
                        set(hit.get("match_channels") or []) | {"sparse", "literal_pin"}
                    )
                    hit["hit_id"] = hit.get("hit_id") or f"pin:chunk:{hit.get('chunk_id')}"
                    literal_pin_rows.append(hit)
                if len(literal_pin_rows) >= pin_slots * 3:
                    break
        path_rows = []
        if "path" not in disabled:
            path_rows = self._repo.search_paths(
                pid,
                query=query,
                path_hints=list(classification.paths),
                limit=channel_limit,
            )
        preferred_paths = {r["file_path"] for r in path_rows if r.get("file_path")}
        preferred_paths.update(classification.paths)
        # Preference terms from user query act as soft path hints.
        for pref in constraints.preferences:
            preferred_paths.add(pref)

        sparse_rows = []
        if "sparse" not in disabled:
            sparse_rows = self._repo.search_chunks_fts(
                pid,
                query,
                limit=channel_limit,
                path_filter=list(preferred_paths)
                if (preferred_paths and classification.query_class.value in {"stack_trace", "config"})
                else None,
            )
        lexical = [] if "lexical" in disabled else self._repo.search_fts(
            pid, query, limit=channel_limit
        )

        # Attach file_class for reranker when available
        paths_for_class = list(
            {
                *(
                    r.get("file_path")
                    for r in exact_rows + zoekt_rows + path_rows + sparse_rows + lexical
                    if r.get("file_path")
                )
            }
        )
        file_classes = self._repo.get_file_classes(pid, paths_for_class)
        for row in exact_rows + zoekt_rows + path_rows + sparse_rows + lexical:
            if row.get("file_path") in file_classes:
                row["file_class"] = file_classes[row["file_path"]]

        if channel_weights:
            # Normalize bm25 alias onto the internal sparse channel key used by fusion.
            if "bm25" in channel_weights and "sparse" not in channel_weights:
                channel_weights = {**channel_weights, "sparse": channel_weights["bm25"]}
            weights = channel_weights
        else:
            weights = classification.weights

        if settings.retrieval_adaptive_rrf_enabled:
            weights = adaptive_channel_weights(
                query,
                weights,
                corpus_idf,
                high_idf=float(settings.retrieval_adaptive_rrf_high_idf),
                low_idf=float(settings.retrieval_adaptive_rrf_low_idf),
            )

        map_rows: list[dict[str, Any]] = []
        map_wanted = plan.run_map
        if map_wanted:
            seed_hits = (exact_rows + zoekt_rows + lexical + sparse_rows)[:12]
            repo_map = build_repo_map(
                self._repo.list_active_symbols_detailed(pid),
                self._repo.list_active_edges(pid),
                seed_symbol_ids=seed_symbol_ids_from_hits(seed_hits),
                seed_paths=list(preferred_paths) or list(classification.paths),
                query_identifiers=list(classification.identifiers),
                limit_files=min(channel_limit, 24),
                limit_symbols=channel_limit,
            )
            for item in repo_map.get("symbols") or []:
                sid = item.get("symbol_id")
                if not sid:
                    continue
                row = self._repo.get_symbol(pid, sid)
                if not row:
                    continue
                row = dict(row)
                row["score"] = float(item.get("score") or 0.0)
                if row.get("file_path") in file_classes:
                    row["file_class"] = file_classes[row["file_path"]]
                map_rows.append(row)

        if mode == "lexical":
            fused = weighted_rrf_merge(
                {
                    "exact": exact_rows,
                    "exact_code": zoekt_rows + literal_pin_rows,
                    "path": path_rows,
                    "sparse": sparse_rows,
                    "lexical": lexical,
                },
                weights=weights,
                limit=gen_limit,
            )
            fused = hierarchical_boost(fused, preferred_paths=preferred_paths)
            fused = feature_rerank(fused, query=query, classification=classification, corpus_idf=corpus_idf)
            fused = apply_constraints(fused, constraints)
            from app.intelligence.retrieval import preserve_and_merge_pins

            fused = preserve_and_merge_pins(
                fused, literal_pin_rows, limit=select_limit, pin_slots=pin_slots
            )
            fused = diversify_hits(fused, limit=select_limit, reserved_pins=pin_slots)
            return [_format_symbol_hit(row, "lexical", classification.query_class.value) for row in fused]

        vector_store = get_vector_store()
        semantic_rows: list[dict[str, Any]] = []
        if plan.run_dense and vector_store is not None:
            try:
                vectors = await embed_texts_async([query], purpose="query")
            except EmbeddingUnavailable as exc:
                logger.warning("index.search.embedding_unavailable", error=str(exc))
                vectors = []
            if vectors:
                seen: set[str] = set()
                for doc_type in (None, "code_chunk", "code_symbol"):
                    semantic_hits = vector_store.search(
                        project_id=project_id,
                        query_vector=vectors[0],
                        limit=dense_limit,
                        doc_type=doc_type,
                    )
                    for symbol_id_value, score in semantic_hits:
                        if not symbol_id_value or symbol_id_value in seen:
                            continue
                        row = self._repo.get_symbol(pid, symbol_id_value)
                        if not row:
                            chunk = self._repo.get_chunk(pid, symbol_id_value)
                            if chunk:
                                row = {
                                    "hit_id": f"chunk:{chunk['chunk_id']}",
                                    "chunk_id": chunk["chunk_id"],
                                    "chunk_text": chunk["text"],
                                    "chunk_kind": chunk["kind"],
                                    "chunk_start_line": chunk["start_line"],
                                    "chunk_end_line": chunk["end_line"],
                                    "file_path": chunk["file_path"],
                                    "symbol_id": chunk.get("symbol_id"),
                                    "evidence_id": chunk.get("evidence_id"),
                                    "evidence_json": chunk.get("evidence_json"),
                                }
                                if chunk.get("symbol_id"):
                                    symbol = self._repo.get_symbol(pid, chunk["symbol_id"])
                                    if symbol:
                                        row.update(symbol)
                            else:
                                continue
                        seen.add(symbol_id_value)
                        row["score"] = score
                        if row.get("file_path") in file_classes:
                            row["file_class"] = file_classes[row["file_path"]]
                        semantic_rows.append(row)
                        if len(semantic_rows) >= dense_limit:
                            break
                    if len(semantic_rows) >= dense_limit:
                        break

        if mode == "semantic":
            if semantic_rows:
                fused = feature_rerank(semantic_rows, query=query, classification=classification, corpus_idf=corpus_idf)
                fused = apply_constraints(fused, constraints)
                fused = diversify_hits(fused, limit=select_limit, reserved_pins=pin_slots)
                return [
                    _format_symbol_hit(row, "semantic", classification.query_class.value)
                    for row in fused
                ]
            fused = weighted_rrf_merge(
                {
                    "exact": exact_rows,
                    "exact_code": zoekt_rows + literal_pin_rows,
                    "path": path_rows,
                    "sparse": sparse_rows,
                    "lexical": lexical,
                    "map": map_rows,
                },
                weights=weights,
                limit=gen_limit,
            )
            fused = hierarchical_boost(fused, preferred_paths=preferred_paths)
            fused = feature_rerank(fused, query=query, classification=classification, corpus_idf=corpus_idf)
            fused = apply_constraints(fused, constraints)
            from app.intelligence.retrieval import preserve_and_merge_pins

            fused = preserve_and_merge_pins(
                fused, literal_pin_rows, limit=select_limit, pin_slots=pin_slots
            )
            fused = diversify_hits(fused, limit=select_limit, reserved_pins=pin_slots)
            return [_format_symbol_hit(row, "lexical", classification.query_class.value) for row in fused]

        seed_for_graph = (
            exact_rows + zoekt_rows + literal_pin_rows + lexical + sparse_rows + semantic_rows + map_rows
        )[:12]
        graph_rows: list[dict[str, Any]] = []
        if plan.run_graph:
            neighbor_map = self._repo.list_neighbor_symbols(
                pid,
                [r["symbol_id"] for r in seed_for_graph if r.get("symbol_id")],
                limit_per=4,
            )
            graph_rows = expand_graph_neighbors(seed_for_graph, neighbor_map=neighbor_map)[
                :graph_limit
            ]
            if settings.dependency_aware_enabled:
                try:
                    from app.intelligence.dependency_aware import retrieve_dependencies

                    seed_ids = [r["symbol_id"] for r in seed_for_graph if r.get("symbol_id")]
                    dar_rows = retrieve_dependencies(
                        self._repo, pid, seed_ids, hops=2, limit=graph_limit
                    )
                    # Prefer DAR rows; keep graph expansion as supplement.
                    seen_dar = {r.get("symbol_id") for r in dar_rows}
                    graph_rows = dar_rows + [
                        r for r in graph_rows if r.get("symbol_id") not in seen_dar
                    ]
                    graph_rows = graph_rows[:graph_limit]
                except Exception as exc:
                    logger.warning("search.dar_failed", error=str(exc))
        for row in graph_rows:
            if row.get("file_path") in file_classes:
                row["file_class"] = file_classes[row["file_path"]]

        fused = weighted_rrf_merge(
            {
                "exact": exact_rows,
                "exact_code": zoekt_rows + literal_pin_rows,
                "path": path_rows,
                "sparse": sparse_rows,
                "lexical": lexical,
                "dense": semantic_rows,
                "graph": graph_rows,
                "map": map_rows,
            },
            weights=weights,
            limit=gen_limit,
        )
        fused = hierarchical_boost(fused, preferred_paths=preferred_paths)
        fused = feature_rerank(fused, query=query, classification=classification, corpus_idf=corpus_idf)
        fused = apply_constraints(fused, constraints)
        from app.intelligence.definition_follow import follow_definitions
        from app.intelligence.retrieval import preserve_and_merge_pins

        try:
            from app.intelligence.neural_rerank import neural_rerank

            fused = neural_rerank(fused, query=query, limit=max(select_limit * 8, 80))
            fused = apply_constraints(fused, constraints)
        except Exception as exc:
            logger.warning("search.neural_rerank_failed", error=str(exc))

        try:
            from app.intelligence.listwise_rerank import maybe_listwise_rerank

            fused = await maybe_listwise_rerank(fused, query=query, select_limit=select_limit)
        except Exception as exc:
            logger.warning("search.listwise_neural_failed", error=str(exc))

        # Voyage rerank-2.5 on a bounded shortlist. Skip when the orchestrator
        # owns per-obligation rerank so we do not stack Voyage on every channel search.
        if settings.retrieval_voyage_rerank_enabled and not getattr(
            settings, "retrieval_orchestrator_enabled", False
        ):
            try:
                from app.intelligence.voyage_rerank import voyage_rerank

                shortlist = fused[: settings.retrieval_listwise_candidates]
                scored = await voyage_rerank(query, shortlist, top_k=len(shortlist))
                if scored:
                    fused = _reorder_by_keys(
                        fused,
                        shortlist,
                        [key for key, _ in scored],
                        tag="voyage_rerank",
                        relevance=dict(scored),
                        weight=settings.retrieval_voyage_rerank_weight,
                    )
            except Exception as exc:
                logger.warning("search.voyage_rerank_failed_fallback_local", error=str(exc))
                try:
                    from app.intelligence.neural_rerank import neural_rerank

                    shortlist = fused[: settings.retrieval_listwise_candidates]
                    reordered = neural_rerank(shortlist, query=query, limit=len(shortlist))
                    for row in reordered:
                        channels = set(row.get("match_channels") or [])
                        channels.add("voyage_rerank_fallback_local")
                        row["match_channels"] = sorted(channels)
                    fused = reordered + fused[len(shortlist) :]
                except Exception as fallback_exc:
                    logger.warning("search.local_rerank_fallback_failed", error=str(fallback_exc))
        # Optional OpenRouter listwise rerank on a bounded shortlist.
        elif settings.retrieval_listwise_enabled and not settings.listwise_neural_enabled:
            try:
                gateway = get_llm_gateway()
                if gateway is not None and getattr(gateway, "is_configured", lambda: False)():
                    shortlist = fused[: settings.retrieval_listwise_candidates]
                    order = [str(k) for k in (await gateway.listwise_rerank(query, shortlist) or [])]
                    if order:
                        fused = _reorder_by_keys(
                            fused,
                            shortlist,
                            order,
                            tag="listwise",
                            relevance={
                                key: 1.0 - (i / len(order)) for i, key in enumerate(order)
                            },
                            weight=settings.retrieval_voyage_rerank_weight,
                        )
            except Exception as exc:  # pragma: no cover
                logger.warning("search.listwise_failed", error=str(exc))

        definition_hits = follow_definitions(
            self._repo,
            pid,
            fused[: max(select_limit, 12)],
            budget=settings.retrieval_definition_budget,
        )

        fused = preserve_and_merge_pins(
            fused, literal_pin_rows, limit=max(select_limit * 2, 24), pin_slots=pin_slots
        )
        fused = diversify_hits(
            fused, limit=select_limit, reserved_pins=pin_slots
        )

        if (
            plan.allow_iterative
            and should_iterate(fused)
            and not getattr(settings, "retrieval_orchestrator_enabled", False)
        ):
            expansions = build_expansion_queries(fused, original_query=query, limit=3)
            secondary: list[dict[str, Any]] = []
            for expansion in expansions:
                secondary.extend(
                    self._repo.search_exact_identifiers(
                        pid, [expansion.split(".")[-1]], limit=8
                    )
                )
                secondary.extend(self._repo.search_chunks_fts(pid, expansion, limit=8))
                secondary.extend(self._repo.search_fts(pid, expansion, limit=8))
            if secondary:
                fused = merge_iterative_hits(fused, secondary, limit=select_limit * 2)
                fused = feature_rerank(
                    fused, query=query, classification=classification, corpus_idf=corpus_idf
                )
                try:
                    from app.intelligence.neural_rerank import neural_rerank as _nr

                    fused = _nr(fused, query=query, limit=max(select_limit * 3, 30))
                except Exception as exc:
                    logger.warning("search.iterative_neural_failed", error=str(exc))
                fused = apply_constraints(fused, constraints)
                fused = preserve_and_merge_pins(
                    fused, literal_pin_rows, limit=select_limit, pin_slots=pin_slots
                )
                fused = diversify_hits(fused, limit=select_limit, reserved_pins=pin_slots)

        # Attach definition hits as trailing metadata (assembler/packer use separately).
        formatted = [
            _format_symbol_hit(row, "hybrid", classification.query_class.value) for row in fused
        ]
        for dhit in definition_hits:
            formatted.append(
                _format_symbol_hit(dhit, "hybrid", classification.query_class.value)
            )
        # Keep primary select_limit first; definitions follow.
        primary = formatted[:select_limit]
        defs = formatted[select_limit:]
        for d in defs:
            d["_zone"] = "definitions"
        out = primary + defs
        if published_generation is not None:
            scoped: list[dict[str, Any]] = []
            for row in out:
                gen = row.get("index_generation")
                if gen is None or int(gen) == published_generation:
                    scoped.append(row)
            return scoped
        return out

    def list_project_files(
        self,
        project_id: UUID | str,
        *,
        path: str | None = None,
        pattern: str | None = None,
        overlay_project_id: UUID | str | None = None,
    ) -> ListingResult:
        """List a directory level, or glob the tree, over the indexed inventory."""
        parent_paths = [
            str(f.get("path") or "") for f in self._repo.list_files(str(project_id))
        ]
        if overlay_project_id is None:
            return build_listing(parent_paths, path=path, pattern=pattern)
        overlay_paths = [
            str(f.get("path") or "") for f in self._repo.list_files(str(overlay_project_id))
        ]
        return build_listing(
            _overlay_wins_paths(parent_paths, overlay_paths),
            path=path,
            pattern=pattern,
        )

    def project_overview(
        self,
        project_id: UUID | str,
        *,
        overlay_project_id: UUID | str | None = None,
    ) -> dict[str, Any]:
        rows = self._repo.list_files(str(project_id))
        if overlay_project_id is not None:
            overlay_rows = self._repo.list_files(str(overlay_project_id))
            overlay_by_path = {
                str(row.get("path") or ""): row for row in overlay_rows if row.get("path")
            }
            merged: list[dict[str, Any]] = list(overlay_by_path.values())
            for row in rows:
                path = str(row.get("path") or "")
                if path and path not in overlay_by_path:
                    merged.append(row)
            rows = merged
        total = len(rows)
        lang_counts: dict[str, int] = {}
        for row in rows:
            lang = str(row.get("language") or "").strip()
            if not lang:
                continue
            lang_counts[lang] = lang_counts.get(lang, 0) + 1
        top_languages = sorted(lang_counts.items(), key=lambda kv: -kv[1])[:5]

        paths = [str(f.get("path") or "") for f in rows if f.get("path")]
        root = build_listing(paths)
        top_dirs = [d.name for d in root.directories[:12]]
        root_files = list(root.files[:8])

        return {
            "total_files": total,
            "top_languages": top_languages,
            "top_dirs": top_dirs,
            "root_files": root_files,
            "indexed": total > 0,
        }

    def read_project_file(
        self,
        project_id: UUID | str,
        *,
        path: str,
        symbol: str | None = None,
        start_line: int | None = None,
        end_line: int | None = None,
        max_lines: int = MAX_READ_LINES,
        overlay_project_id: UUID | str | None = None,
    ) -> FileReadResult:
        if overlay_project_id is not None:
            overlay_hit = self._read_project_file_one(
                overlay_project_id,
                path=path,
                symbol=symbol,
                start_line=start_line,
                end_line=end_line,
                max_lines=max_lines,
            )
            if overlay_hit.kind != "not_found":
                return overlay_hit
        return self._read_project_file_one(
            project_id,
            path=path,
            symbol=symbol,
            start_line=start_line,
            end_line=end_line,
            max_lines=max_lines,
        )

    def _read_project_file_one(
        self,
        project_id: UUID | str,
        *,
        path: str,
        symbol: str | None,
        start_line: int | None,
        end_line: int | None,
        max_lines: int,
    ) -> FileReadResult:
        pid = str(project_id)
        rows = self._repo.list_files(pid)
        paths = [str(f.get("path") or "") for f in rows if f.get("path")]
        resolved = resolve_file(paths, path)
        if resolved is None:
            return FileReadResult(
                kind="not_found",
                path=path,
                candidates=file_candidates(paths, path),
            )
        target, resolved_from = resolved
        language = ""
        for row in rows:
            if str(row.get("path") or "") == target:
                language = str(row.get("language") or "")
                break
        chunk_ids = self._repo.list_chunk_ids_for_paths(pid, [target])
        chunks = self._repo.list_chunks_by_ids(pid, chunk_ids)
        symbol_rows = self._repo.list_symbols_in_file(
            pid, target, limit=OUTLINE_SYMBOL_LIMIT
        )
        return build_file_read(
            path=target.replace("\\", "/"),
            resolved_from=resolved_from,
            language=language,
            chunks=chunks,
            symbol_rows=symbol_rows,
            symbol=symbol,
            start_line=start_line,
            end_line=end_line,
            max_lines=max_lines,
        )

    def grep_project_files(
        self,
        project_id: UUID | str,
        *,
        pattern: str,
        path: str | None = None,
        case_sensitive: bool = True,
        max_results: int = MAX_GREP_MATCHES,
        overlay_project_id: UUID | str | None = None,
    ) -> GrepResult:
        """Regex line search over indexed file content — no ranking, no embeddings."""
        try:
            regex = re.compile(pattern, 0 if case_sensitive else re.IGNORECASE)
        except re.error as exc:
            return GrepResult(kind="invalid_pattern", pattern=pattern, error=str(exc))

        parent_matches, truncated = self._grep_one_project(
            project_id, regex, path, max_results
        )
        if overlay_project_id is None:
            return build_grep(parent_matches, pattern=pattern, path=path, truncated=truncated)

        overlay_matches, overlay_truncated = self._grep_one_project(
            overlay_project_id, regex, path, max_results
        )
        overlay_paths = {m["path"] for m in overlay_matches}
        merged = overlay_matches + [m for m in parent_matches if m["path"] not in overlay_paths]
        merged.sort(key=lambda m: (m["path"], m["line"]))
        merged = merged[:max_results]
        return build_grep(
            merged,
            pattern=pattern,
            path=path,
            truncated=truncated or overlay_truncated or len(merged) >= max_results,
        )

    def _grep_one_project(
        self,
        project_id: UUID | str,
        regex: re.Pattern[str],
        path_prefix: str | None,
        max_results: int,
    ) -> tuple[list[dict[str, Any]], bool]:
        pid = str(project_id)
        paths = [str(r.get("path") or "") for r in self._repo.list_files(pid) if r.get("path")]
        if path_prefix:
            norm = path_prefix.replace("\\", "/").strip("/")
            paths = [p for p in paths if p == norm or p.startswith(norm + "/")]
        if not paths:
            return [], False

        chunk_ids = self._repo.list_chunk_ids_for_paths(pid, paths)
        chunks = self._repo.list_chunks_by_ids(pid, chunk_ids)
        chunks.sort(key=lambda c: (str(c.get("file_path") or ""), int(c.get("start_line") or 0)))

        matches: list[dict[str, Any]] = []
        seen: set[tuple[str, int]] = set()
        for chunk in chunks:
            file_path = str(chunk.get("file_path") or "").replace("\\", "/")
            text = strip_chunk_header(str(chunk.get("text") or ""))
            start_line = int(chunk.get("start_line") or 1)
            for offset, line in enumerate(text.split("\n")):
                if not regex.search(line):
                    continue
                key = (file_path, start_line + offset)
                if key in seen:
                    continue
                seen.add(key)
                matches.append({"path": file_path, "line": key[1], "text": line})
                if len(matches) >= max_results:
                    return matches, True
        return matches, False

    def fetch_manifests(
        self,
        project_id: UUID | str,
        *,
        query: str = "",
        names: tuple[str, ...] = MANIFEST_FILENAMES,
        limit: int = 6,
        max_chars_per_file: int = 6000,
        overlay_project_id: UUID | str | None = None,
    ) -> list[dict[str, Any]]:
        """Return manifest/config files by exact filename, most-authoritative first.

        Questions about a project's stack are answered by files that describe
        dependencies, not by files that use them, and those never win a
        similarity contest against application code. They are addressed by
        name here instead of hoped for from ranking.
        """
        if overlay_project_id is not None:
            overlay = self.fetch_manifests(
                overlay_project_id,
                query=query,
                names=names,
                limit=limit,
                max_chars_per_file=max_chars_per_file,
            )
            parent = self.fetch_manifests(
                project_id,
                query=query,
                names=names,
                limit=limit,
                max_chars_per_file=max_chars_per_file,
            )
            overlay_paths = {str(row.get("file_path") or "") for row in overlay}
            return overlay + [
                row for row in parent if str(row.get("file_path") or "") not in overlay_paths
            ]
        pid = str(project_id)
        lowered = tuple(n.lower() for n in names)
        paths = [
            str(f.get("path") or "").replace("\\", "/")
            for f in self._repo.list_files(pid)
        ]

        def _is_split_requirements(path: str) -> bool:
            segs = path.lower().split("/")
            return path.lower().endswith(".txt") and "requirements" in segs[:-1]

        matched = [
            p for p in paths
            if p and (p.lower().endswith(lowered) or _is_split_requirements(p))
        ]
        if not matched:
            return []

        query_lower = (query or "").lower()

        def rank_key(path: str) -> tuple[int, int, str]:
            base = path.rsplit("/", 1)[-1].lower()
            tier = next(
                (i for i, group in enumerate(_MANIFEST_PRIORITY) if base in group),
                len(_MANIFEST_PRIORITY),
            )
            if _is_split_requirements(path):
                tier = 0
            depth = path.count("/")
            keywords = _MANIFEST_KEYWORDS.get(base, ())
            keyword_hit = any(k in query_lower for k in keywords)
            if not keyword_hit and _is_split_requirements(path):
                keyword_hit = any(k in query_lower for k in ("depend", "requirement", "package"))
            parent_dir = path.rsplit("/", 2)[-2].lower() if "/" in path else ""
            if not keyword_hit and parent_dir in _DEV_TOOLING_DIRS:
                keyword_hit = any(h in query_lower for h in _DEV_TOOLING_QUERY_HINTS)
            not_primary_variant = 1 if (
                _is_split_requirements(path) and base.rsplit(".", 1)[0] not in _PRIMARY_REQUIREMENTS_NAMES
            ) else 0
            return (tier, (0 if keyword_hit else 10) + depth + not_primary_variant, path)

        matched.sort(key=rank_key)
        selected: list[str] = []
        split_req_count = 0
        split_req_cap = max(1, limit // 3)
        for path in matched:
            if _is_split_requirements(path):
                if split_req_count >= split_req_cap:
                    continue
                split_req_count += 1
            selected.append(path)
            if len(selected) >= limit:
                break

        # Read chunks rather than symbols: package.json, requirements.txt and
        # friends carry no code symbols, so a symbol lookup finds nothing for
        # exactly the files that answer these questions best.
        chunks = self._repo.list_chunks_by_ids(
            pid, self._repo.list_chunk_ids_for_paths(pid, selected)
        )
        by_path: dict[str, list[dict[str, Any]]] = {}
        for chunk in chunks:
            path = str(chunk.get("file_path") or "").replace("\\", "/")
            by_path.setdefault(path, []).append(chunk)

        out: list[dict[str, Any]] = []
        for path in selected:
            file_chunks = sorted(
                by_path.get(path, []), key=lambda c: int(c.get("chunk_index") or 0)
            )
            if not file_chunks:
                continue
            whole = sum(len(str(c.get("text") or "")) for c in file_chunks)
            if whole <= max_chars_per_file:
                chosen = file_chunks
            else:
                query_words = [w for w in query_lower.split() if len(w) >= 4]
                relevant = [
                    c for c in file_chunks
                    if query_words and any(w in str(c.get("text") or "").lower() for w in query_words)
                ]
                rest = [c for c in file_chunks if c not in relevant]
                chosen = []
                used = 0
                for c in relevant + rest:
                    t = str(c.get("text") or "")
                    if used + len(t) > max_chars_per_file:
                        continue
                    chosen.append(c)
                    used += len(t)
                chosen.sort(key=lambda c: int(c.get("chunk_index") or 0))
            text_parts = [str(c.get("text") or "") for c in chosen]
            if len(chosen) < len(file_chunks):
                text_parts.append("... (truncated; some sections of this file omitted)")
            first, last = file_chunks[0], file_chunks[-1]
            out.append(
                {
                    "hit_id": f"manifest:{first.get('chunk_id')}",
                    "chunk_id": first.get("chunk_id"),
                    "symbol_id": first.get("symbol_id"),
                    "qualified_name": path,
                    "name": path.rsplit("/", 1)[-1],
                    "file_path": path,
                    "kind": first.get("kind") or "file",
                    "chunk_text": "\n".join(text_parts),
                    "body_snippet": "\n".join(text_parts),
                    "chunk_start_line": first.get("start_line"),
                    "chunk_end_line": last.get("end_line"),
                    "start_line": first.get("start_line"),
                    "end_line": last.get("end_line"),
                    "score": 1.0,
                    "source": "manifest",
                    "query_class": "repo_meta",
                    "match_channels": ["manifest"],
                }
            )
        return out


def _reorder_by_keys(
    fused: list[dict[str, Any]],
    shortlist: list[dict[str, Any]],
    order: list[str],
    *,
    tag: str,
    relevance: dict[str, float] | None = None,
    weight: float = 1.0,
) -> list[dict[str, Any]]:
    """Apply a reranker's ordering to ``fused``.

    When ``relevance`` is given, the reranker's score is folded into each row's
    ``score`` and non-reranked rows are damped below the reranked block, so
    later score-ordered stages preserve this ordering rather than discarding it.
    """
    from app.intelligence.retrieval import candidate_key

    by_key = {candidate_key(h, i): h for i, h in enumerate(shortlist)}
    index_of = {candidate_key(h, i): i for i, h in enumerate(shortlist)}

    base_scores = [float(h.get("score") or 0.0) for h in shortlist]
    score_floor = min(base_scores) if base_scores else 0.0
    score_ceiling = max(base_scores) if base_scores else 0.0
    span = max(score_ceiling - score_floor, 1e-6)

    reordered: list[dict[str, Any]] = []
    seen_k: set[str] = set()
    for key in order:
        k = str(key)
        row = by_key.get(k)
        if row is None or k in seen_k:
            continue
        seen_k.add(k)
        hit = dict(row)
        channels = set(hit.get("match_channels") or [])
        channels.add(tag)
        hit["match_channels"] = sorted(channels)
        if relevance is not None:
            rel = float(relevance.get(k, 0.0))
            hit[f"{tag}_score"] = round(rel, 4)
            hit["rerank_score"] = round(rel, 4)
            hit["score"] = score_floor + span * (1.0 + weight * rel)
        reordered.append(hit)

    trailing = [
        (index_of[k], by_key[k]) for k in by_key if k not in seen_k
    ]
    trailing.sort(key=lambda pair: pair[0])
    for _, row in trailing:
        hit = dict(row)
        if relevance is not None:
            hit["score"] = min(float(hit.get("score") or 0.0), score_floor)
        reordered.append(hit)

    return reordered + fused[len(shortlist) :]


def _format_symbol_hit(
    row: dict[str, Any],
    source: str,
    query_class: str | None = None,
) -> dict[str, Any]:
    return {
        "symbol_id": row.get("symbol_id"),
        "hit_id": row.get("hit_id"),
        "name": row.get("name"),
        "kind": row.get("kind"),
        "qualified_name": row.get("qualified_name"),
        "file_path": row.get("file_path"),
        "start_line": row.get("start_line"),
        "end_line": row.get("end_line"),
        "signature": row.get("signature"),
        "summary": row.get("summary"),
        "community_id": row.get("community_id"),
        "score": row.get("score"),
        "source": source,
        "query_class": query_class,
        "match_channels": [
            ("bm25" if ch == "sparse" else ch) for ch in (row.get("match_channels") or [])
        ]
        if row.get("match_channels")
        else None,
        "channel_scores": row.get("channel_scores"),
        "channel_ranks": row.get("channel_ranks"),
        "rerank_features": row.get("rerank_features"),
        "rerank_score": row.get("rerank_score"),
        "definition_reason": row.get("definition_reason"),
        "chunk_id": row.get("chunk_id"),
        "chunk_kind": row.get("chunk_kind"),
        "chunk_start_line": row.get("chunk_start_line"),
        "chunk_end_line": row.get("chunk_end_line"),
        "chunk_text": row.get("chunk_text"),
        "body_snippet": row.get("body_snippet"),
        "evidence_id": row.get("evidence_id"),
        "evidence_json": row.get("evidence_json"),
        "_zone": row.get("_zone"),
    }


def _rrf_merge(
    lexical_rows: list[dict[str, Any]],
    semantic_rows: list[dict[str, Any]],
    *,
    limit: int,
    k: int = 60,
) -> list[dict[str, Any]]:
    """Legacy 2-channel RRF kept for tests/callers."""
    from app.intelligence.retrieval import weighted_rrf_merge

    return [
        _format_symbol_hit(row, "hybrid")
        for row in weighted_rrf_merge(
            {"lexical": lexical_rows, "dense": semantic_rows},
            weights={"lexical": 1.0, "dense": 1.0},
            limit=limit,
            k=k,
        )
    ]
