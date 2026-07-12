from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from uuid import UUID

from app.core.enums import IndexStatus
from app.core.logging import get_logger
from app.infrastructure.gemini_gateway import get_gemini_gateway
from app.infrastructure.qdrant_client import get_vector_store
from app.intelligence.analytics import (
    build_networkx_graph,
    god_nodes,
    graph_diff,
    suggest_questions,
    surprising_connections,
)
from app.intelligence.cluster import community_labels, detect_communities
from app.intelligence.embedder import build_embed_text, embed_texts_async
from app.intelligence.graph_build import build_cross_file_edges, build_file_payload
from app.intelligence.hashing import build_merkle_root, sha256_hex
from app.intelligence.parse_cache import file_content_hash, load_cached, save_cached
from app.intelligence.parser import parse_file, parsed_from_cache_dict, parsed_to_cache_dict
from app.intelligence.repository import IntelligenceRepository, qdrant_point_id
from app.intelligence.scanner import scan_directory

logger = get_logger(__name__)

_PARSE_CACHE_ROOT = Path("/data/parse-cache")


def _hash_file(path: Path) -> str:
    return sha256_hex(path.read_bytes())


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
        )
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
            content_hash = entry.get("content_hash") or sha256_hex(content.encode("utf-8"))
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
        )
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
        entry: dict[str, Any] = {
            "path": path,
            "content_hash": content_hash,
            "language": language,
            "domain": _infer_domain(path),
            "source_stream": provenance,
        }
        if provenance == "local":
            entry["local_hash"] = content_hash
        else:
            entry["remote_hash"] = content_hash
        return entry


def _infer_domain(path: str) -> str | None:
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
    ) -> tuple[int, int]:
        pid = str(project_id)
        self._repo.ensure_project(pid)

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
        )

        await self._apply_vectors(project_id, symbols, vectors)
        if deleted_symbol_ids:
            await self._delete_vectors(deleted_symbol_ids)
        if deleted_paths:
            tombstoned = self._repo.list_symbol_ids_for_paths(pid, deleted_paths)
            if tombstoned:
                await self._delete_vectors(tombstoned)
        await self._maybe_summarize_symbols(project_id, symbols)

        if status in {IndexStatus.READY_STRUCTURAL, IndexStatus.READY_SEMANTIC}:
            try:
                self._enrich_cross_file_edges(pid)
                self._graph.analyze_project(project_id, batch_seq=batch_seq)
            except Exception as exc:
                logger.warning("graph.analysis_failed", project_id=pid, error=str(exc))

        if deleted_paths or deleted_symbol_ids:
            self._repo.hard_delete_tombstones(pid, older_than_days=0)

        logger.info(
            "index.batch_applied",
            project_id=pid,
            batch_seq=batch_seq,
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
    ) -> None:
        vector_store = get_vector_store()
        if vector_store is None:
            return

        vector_by_symbol = {v["symbol_id"]: v["vector"] for v in vectors if v.get("vector")}

        pending: list[tuple[str, list[float], dict[str, Any]]] = []
        missing_texts: list[str] = []
        missing_meta: list[dict[str, Any]] = []

        for sym in symbols:
            sid = sym["symbol_id"]
            vector = vector_by_symbol.get(sid)
            if vector is None:
                text = build_embed_text(
                    qualified_name=sym["qualified_name"],
                    signature=sym.get("signature"),
                    docstring=sym.get("docstring"),
                    summary=sym.get("summary"),
                )
                missing_texts.append(text)
                missing_meta.append(sym)
                continue
            pending.append(
                (
                    qdrant_point_id(sid),
                    vector,
                    {
                        "symbol_id": sid,
                        "qualified_name": sym["qualified_name"],
                        "file_path": sym["file_path"],
                    },
                )
            )

        if missing_texts:
            generated = await embed_texts_async(missing_texts)
            for sym, vector in zip(missing_meta, generated, strict=True):
                sid = sym["symbol_id"]
                pending.append(
                    (
                        qdrant_point_id(sid),
                        vector,
                        {
                            "symbol_id": sid,
                            "qualified_name": sym["qualified_name"],
                            "file_path": sym["file_path"],
                        },
                    )
                )

        vector_store.upsert_vectors(project_id=project_id, points=pending)

    async def _maybe_summarize_symbols(self, project_id: UUID, symbols: list[dict[str, Any]]) -> None:
        gateway = get_gemini_gateway()
        pid = str(project_id)
        for sym in symbols:
            if sym.get("summary") or sym.get("docstring"):
                continue
            signature = sym.get("signature") or ""
            if len(signature) < 80:
                continue
            summary = await gateway.summarize_symbol(
                qualified_name=sym["qualified_name"],
                signature=signature,
                docstring=sym.get("docstring"),
            )
            if summary:
                sym["summary"] = summary
                self._repo.update_symbol_summary(pid, sym["symbol_id"], summary)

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
        pid = str(project_id)
        lexical = self._repo.search_fts(pid, query, limit=limit)
        if mode == "lexical":
            return [_format_symbol_hit(row, "lexical") for row in lexical]

        vector_store = get_vector_store()
        semantic_rows: list[dict[str, Any]] = []
        if vector_store is not None and mode in {"semantic", "hybrid"}:
            vectors = await embed_texts_async([query])
            if vectors:
                semantic_hits = vector_store.search(
                    project_id=project_id,
                    query_vector=vectors[0],
                    limit=limit,
                )
                for symbol_id_value, score in semantic_hits:
                    row = self._repo.get_symbol(pid, symbol_id_value)
                    if row:
                        row["score"] = score
                        semantic_rows.append(row)

        if mode == "semantic":
            if semantic_rows:
                return [_format_symbol_hit(row, "semantic") for row in semantic_rows]
            return [_format_symbol_hit(row, "lexical") for row in lexical]

        if mode == "hybrid" and semantic_rows:
            return _rrf_merge(lexical, semantic_rows, limit=limit)

        return [_format_symbol_hit(row, "lexical") for row in lexical]


def _format_symbol_hit(row: dict[str, Any], source: str) -> dict[str, Any]:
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
    }


def _rrf_merge(
    lexical_rows: list[dict[str, Any]],
    semantic_rows: list[dict[str, Any]],
    *,
    limit: int,
    k: int = 60,
) -> list[dict[str, Any]]:
    scores: dict[str, float] = {}
    meta: dict[str, dict[str, Any]] = {}

    for rank, row in enumerate(lexical_rows, start=1):
        sid = row["symbol_id"]
        scores[sid] = scores.get(sid, 0.0) + 1.0 / (k + rank)
        meta[sid] = row

    for rank, row in enumerate(semantic_rows, start=1):
        sid = row["symbol_id"]
        scores[sid] = scores.get(sid, 0.0) + 1.0 / (k + rank)
        meta[sid] = row

    ordered = sorted(scores.items(), key=lambda item: item[1], reverse=True)[:limit]
    return [
        _format_symbol_hit({**meta[sid], "score": score}, "hybrid")
        for sid, score in ordered
        if sid in meta
    ]
