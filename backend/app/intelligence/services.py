from __future__ import annotations

import json
from pathlib import Path
from collections.abc import Awaitable, Callable
from typing import Any
from uuid import UUID

from app.core.enums import IndexStatus
from app.core.logging import get_logger
from app.infrastructure.llm_gateway import get_llm_gateway
from app.infrastructure.qdrant_client import get_vector_store
from app.intelligence.analytics import (
    build_networkx_graph,
    god_nodes,
    graph_diff,
    suggest_questions,
    surprising_connections,
)
from app.intelligence.chunks import build_chunks_for_symbols
from app.intelligence.cluster import community_labels, detect_communities
from app.intelligence.embedder import build_embed_text, embed_texts_async, get_embed_model
from app.intelligence.hashing import sha256_text
from app.intelligence.file_class import classify_file
from app.intelligence.graph_build import (
    _drop_superseded_ambiguous_calls,
    build_cross_file_edges,
    build_file_payload,
)
from app.intelligence.hashing import build_merkle_root, normalize_newlines, sha256_hex
from app.intelligence.parse_cache import file_content_hash, load_cached, save_cached
from app.intelligence.parser import parse_file, parsed_from_cache_dict, parsed_to_cache_dict
from app.intelligence.repository import IntelligenceRepository, qdrant_point_id
from app.intelligence.scanner import scan_directory

logger = get_logger(__name__)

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
        scan = scan_directory(root_path, content_hasher=_hash_file)
        merkle_root = build_merkle_root({f.path: f.content_hash for f in scan.files})

        files: list[dict[str, Any]] = []
        symbols: list[dict[str, Any]] = []
        edges: list[dict[str, Any]] = []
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
            root_path=str(root_path) if root_path else None,
        )
        resolved_calls = [
            e for e in cross_edges if e.get("edge_type") == "calls" and e.get("to_symbol_id")
        ]
        edges = _drop_superseded_ambiguous_calls(edges, resolved_calls)
        edges.extend(cross_edges)

        return {
            "merkle_root": merkle_root,
            "files": files,
            "symbols": symbols,
            "edges": edges,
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
        symbols_by_file: dict[str, list[dict[str, Any]]] = {}
        imports_by_file: dict[str, list[str]] = {}
        cache_base = cache_root or _PARSE_CACHE_ROOT / pid

        for entry in entries:
            path = entry["path"]
            content = entry.get("content") or ""
            language = entry.get("language") or "python"
            content_hash = entry.get("content_hash") or sha256_hex(
                normalize_newlines(content.encode("utf-8"))
            )
            files.append(self._file_entry(path, content_hash, language, provenance))

            raw = content.encode("utf-8")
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
        return {
            "merkle_root": merkle_root,
            "files": files,
            "symbols": symbols,
            "edges": edges,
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
        replace_snapshot: bool = False,
    ) -> tuple[int, int]:
        pid = str(project_id)
        self._repo.ensure_project(pid)
        self.last_retired_symbol_ids = []

        language_by_path = {f["path"]: f.get("language") for f in files}
        chunk_rows = chunks
        if chunk_rows is None:
            chunk_rows = build_chunks_for_symbols(
                project_id=pid,
                symbols=symbols,
                language_by_path=language_by_path,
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
                        "ready",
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
        model_name = get_embed_model()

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
            generated = await embed_texts_async(missing_texts)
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
                    (chunk["chunk_id"], sha256_text(chunk["text"]), "ready")
                    for chunk in chunks
                ],
            )
            return

        model_name = get_embed_model()
        chunk_texts: list[str] = []
        chunk_hashes: list[str] = []
        for chunk in chunks:
            text = chunk["text"]
            chunk_texts.append(text)
            chunk_hashes.append(sha256_text(text))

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
            generated = await embed_texts_async(missing_texts)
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
        for chunk, vector, embed_hash in zip(chunks, chunk_vectors, chunk_hashes, strict=True):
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
                for chunk, embed_hash in zip(chunks, chunk_hashes, strict=True)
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

        gateway = get_llm_gateway()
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
                    f"summary-v1|{settings.llm_model}|{settings.gemini_model}|"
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

            if items:
                summaries = await gateway.summarize_symbols_batch(items)
                if summaries:
                    for sym in batch:
                        summary = summaries.get(sym["symbol_id"])
                        if summary:
                            sym["summary"] = summary
                            self._repo.update_symbol_summary(pid, sym["symbol_id"], summary)
                            cached_entries.append((summary_hashes[sym["symbol_id"]], summary))
                else:
                    logger.warning(
                        "llm.summary_batch_empty",
                        project_id=pid,
                        batch_size=len(batch),
                        offset=cursor,
                    )
                    raise RuntimeError("LLM summary batch returned no summaries")
            if cached_entries:
                self._repo.set_summary_cache(cached_entries)
            unresolved = [sym["symbol_id"] for sym in batch if not sym.get("summary")]
            if unresolved:
                raise RuntimeError(
                    f"LLM summary batch omitted {len(unresolved)} symbol(s)"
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


class QueryService:
    def __init__(self, repository: IntelligenceRepository) -> None:
        self._repo = repository
        self._graph = GraphAnalysisService(repository)

    def get_status(self, project_id: UUID) -> dict[str, Any] | None:
        return self._repo.get_project_index(str(project_id))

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

    def resolve_symbol(self, project_id: UUID, path: str, line: int) -> dict[str, Any] | None:
        return self._repo.resolve_symbol_at_line(str(project_id), path, line)

    def get_context(self, project_id: UUID, symbol_id_value: str, hops: int = 2) -> dict[str, Any]:
        return self._repo.get_symbol_context(str(project_id), symbol_id_value, hops=hops)

    async def search(
        self,
        project_id: UUID,
        query: str,
        *,
        limit: int = 20,
        mode: str = "hybrid",
    ) -> list[dict[str, Any]]:
        from app.intelligence.query_classify import classify_query
        from app.intelligence.retrieval import (
            diversify_hits,
            expand_graph_neighbors,
            feature_rerank,
            hierarchical_boost,
            weighted_rrf_merge,
        )

        pid = str(project_id)
        classification = classify_query(query)
        channel_limit = max(limit * 2, 20)

        exact_rows = self._repo.search_exact_identifiers(
            pid, list(classification.identifiers), limit=channel_limit
        )
        path_rows = self._repo.search_paths(
            pid,
            query=query,
            path_hints=list(classification.paths),
            limit=channel_limit,
        )
        preferred_paths = {r["file_path"] for r in path_rows if r.get("file_path")}
        preferred_paths.update(classification.paths)

        sparse_rows = self._repo.search_chunks_fts(
            pid,
            query,
            limit=channel_limit,
            path_filter=list(preferred_paths) if (
                preferred_paths and classification.query_class.value in {"stack_trace", "config"}
            ) else None,
        )
        lexical = self._repo.search_fts(pid, query, limit=channel_limit)

        # Attach file_class for reranker when available
        paths_for_class = list(
            {
                *(r.get("file_path") for r in exact_rows + path_rows + sparse_rows + lexical if r.get("file_path"))
            }
        )
        file_classes = self._repo.get_file_classes(pid, paths_for_class)
        for row in exact_rows + path_rows + sparse_rows + lexical:
            if row.get("file_path") in file_classes:
                row["file_class"] = file_classes[row["file_path"]]

        if mode == "lexical":
            fused = weighted_rrf_merge(
                {
                    "exact": exact_rows,
                    "path": path_rows,
                    "sparse": sparse_rows,
                    "lexical": lexical,
                },
                weights=classification.weights,
                limit=limit * 3,
            )
            fused = hierarchical_boost(fused, preferred_paths=preferred_paths)
            fused = feature_rerank(fused, query=query, classification=classification)
            fused = diversify_hits(fused, limit=limit)
            return [_format_symbol_hit(row, "lexical", classification.query_class.value) for row in fused]

        vector_store = get_vector_store()
        semantic_rows: list[dict[str, Any]] = []
        if vector_store is not None and mode in {"semantic", "hybrid"}:
            vectors = await embed_texts_async([query])
            if vectors:
                seen: set[str] = set()
                for doc_type in (None, "code_chunk", "code_symbol"):
                    semantic_hits = vector_store.search(
                        project_id=project_id,
                        query_vector=vectors[0],
                        limit=channel_limit,
                        doc_type=doc_type,
                    )
                    for symbol_id_value, score in semantic_hits:
                        if not symbol_id_value or symbol_id_value in seen:
                            continue
                        row = self._repo.get_symbol(pid, symbol_id_value)
                        if not row:
                            # Might be a chunk id or file_overview point — try path boost via chunk lookup
                            continue
                        seen.add(symbol_id_value)
                        row["score"] = score
                        if row.get("file_path") in file_classes:
                            row["file_class"] = file_classes[row["file_path"]]
                        semantic_rows.append(row)
                        if len(semantic_rows) >= channel_limit:
                            break
                    if len(semantic_rows) >= channel_limit:
                        break

        if mode == "semantic":
            if semantic_rows:
                fused = feature_rerank(semantic_rows, query=query, classification=classification)
                fused = diversify_hits(fused, limit=limit)
                return [
                    _format_symbol_hit(row, "semantic", classification.query_class.value)
                    for row in fused
                ]
            fused = weighted_rrf_merge(
                {
                    "exact": exact_rows,
                    "path": path_rows,
                    "sparse": sparse_rows,
                    "lexical": lexical,
                },
                weights=classification.weights,
                limit=limit * 3,
            )
            fused = hierarchical_boost(fused, preferred_paths=preferred_paths)
            fused = feature_rerank(fused, query=query, classification=classification)
            fused = diversify_hits(fused, limit=limit)
            return [_format_symbol_hit(row, "lexical", classification.query_class.value) for row in fused]

        seed_for_graph = (exact_rows + lexical + sparse_rows + semantic_rows)[:8]
        neighbor_map = self._repo.list_neighbor_symbols(
            pid, [r["symbol_id"] for r in seed_for_graph if r.get("symbol_id")]
        )
        graph_rows = expand_graph_neighbors(seed_for_graph, neighbor_map=neighbor_map)
        for row in graph_rows:
            if row.get("file_path") in file_classes:
                row["file_class"] = file_classes[row["file_path"]]

        fused = weighted_rrf_merge(
            {
                "exact": exact_rows,
                "path": path_rows,
                "sparse": sparse_rows,
                "lexical": lexical,
                "dense": semantic_rows,
                "graph": graph_rows,
            },
            weights=classification.weights,
            limit=limit * 4,
        )
        fused = hierarchical_boost(fused, preferred_paths=preferred_paths)
        fused = feature_rerank(fused, query=query, classification=classification)
        fused = diversify_hits(fused, limit=limit)
        return [_format_symbol_hit(row, "hybrid", classification.query_class.value) for row in fused]


def _format_symbol_hit(
    row: dict[str, Any],
    source: str,
    query_class: str | None = None,
) -> dict[str, Any]:
    return {
        "symbol_id": row["symbol_id"],
        "qualified_name": row["qualified_name"],
        "file_path": row["file_path"],
        "start_line": row["start_line"],
        "end_line": row["end_line"],
        "signature": row.get("signature"),
        "summary": row.get("summary"),
        "community_id": row.get("community_id"),
        "score": row.get("score"),
        "source": source,
        "query_class": query_class,
        "match_channels": row.get("match_channels"),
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
