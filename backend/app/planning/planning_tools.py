"""Planning tool executor — reuses chat ContextAssembler + index repo APIs."""

from __future__ import annotations

import asyncio
import hashlib
import json
from typing import Any

from app.context.prompt_block import format_context_block
from app.core.logging import get_logger
from app.planning.feature_locator import build_search_query, skeleton_from_hit
from app.planning.planning_decompose import merged_assemble_query

logger = get_logger(__name__)

_SEARCH_LIMIT = 12
_PACK_MAX = 8000
_assemble_cache: dict[str, dict[str, Any]] = {}


def _norm(path: str) -> str:
    return (path or "").replace("\\", "/").strip()


def _assemble_cache_key(project_id: Any, ledger: Any) -> str:
    payload = {
        "project_id": str(project_id),
        "request": ledger.original_request or "",
        "answers": ledger.task_ledger.get("answer_log") or [],
        "brief": ledger.progress.get("planning_brief") or {},
    }
    blob = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()


def invalidate_assemble_cache() -> None:
    _assemble_cache.clear()


def clear_stale_retrieval_if_needed(ledger: Any, project_id: Any, repo: Any | None) -> None:
    """Drop cached retrieval when project or index generation changes."""
    from app.planning.repo_profile import _generation

    generation = _generation(repo, str(project_id))
    cache_key = f"{project_id}:{generation}"
    if ledger.progress.get("retrieval_cache_key") == cache_key:
        return
    for key in (
        "tool_search",
        "tool_summaries",
        "impl_seeds",
        "seeds",
        "skeletons",
        "_partial_assembled",
        "retrieval_meta",
        "retrieval_blocked",
    ):
        ledger.progress.pop(key, None)
    ledger.progress["retrieval_cache_key"] = cache_key
    invalidate_assemble_cache()


def _symbol_row(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "file_path": row.get("file_path") or row.get("path"),
        "name": row.get("qualified_name") or row.get("name"),
        "kind": row.get("kind"),
        "summary": (row.get("summary") or "")[:200],
        "start_line": row.get("start_line"),
        "end_line": row.get("end_line"),
        "symbol_id": row.get("symbol_id"),
    }


def _pack_assembled_result(
    *,
    query: str,
    assembled: Any,
    partial: bool = False,
) -> dict[str, Any]:
    ctx = assembled.to_retrieved_context() if hasattr(assembled, "to_retrieved_context") else {}
    pack_excerpt = ""
    try:
        block = format_context_block(ctx)
        pack_excerpt = (block or "")[:_PACK_MAX]
    except Exception:
        pack_excerpt = ""

    symbols = ctx.get("symbols") or []
    compact_symbols = [_symbol_row(sym) for sym in symbols[: _SEARCH_LIMIT]]
    answerability = ctx.get("answerability") or getattr(assembled, "answerability", None) or {}
    pack = ctx.get("pack") or getattr(assembled, "pack", None) or {}
    coverage_pack = {}
    if isinstance(pack, dict):
        coverage_pack = pack.get("coverage_pack") or {}

    uncovered = list(answerability.get("uncovered_obligations") or []) if isinstance(answerability, dict) else []
    missing_entities = list(answerability.get("missing_entities") or []) if isinstance(answerability, dict) else []

    return {
        "query": query,
        "symbols": compact_symbols,
        "confidence": float(getattr(assembled, "confidence", 0.0) or ctx.get("confidence") or 0.0),
        "pack_excerpt": pack_excerpt,
        "retrieval_trace": getattr(assembled, "retrieval_trace", None),
        "answerability": answerability,
        "uncovered_obligations": uncovered,
        "missing_entities": missing_entities,
        "scaffold_mode": str(getattr(assembled, "mode", "") or ctx.get("mode") or "") == "scaffold",
        "coverage_pack": coverage_pack,
        "warnings": list(getattr(assembled, "warnings", None) or ctx.get("warnings") or []),
        "partial": partial,
    }


def _sync_retrieval_blocked(ledger: Any, result: dict[str, Any]) -> None:
    if not result.get("symbols") and float(result.get("confidence") or 0) == 0:
        ledger.progress["retrieval_blocked"] = True
    else:
        ledger.progress.pop("retrieval_blocked", None)


def _per_obligation_top(coverage_pack: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not isinstance(coverage_pack, dict):
        return []
    raw = coverage_pack.get("per_obligation_top") or coverage_pack.get("obligations") or []
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for row in raw[:12]:
        if isinstance(row, dict):
            out.append(
                {
                    "obligation_id": row.get("obligation_id") or row.get("id"),
                    "file_path": row.get("file_path") or row.get("path"),
                    "score": row.get("score"),
                }
            )
    return out


def _store_retrieval_meta(ledger: Any, result: dict[str, Any]) -> None:
    coverage_pack = result.get("coverage_pack") if isinstance(result.get("coverage_pack"), dict) else {}
    ledger.progress["retrieval_meta"] = {
        "answerability": result.get("answerability"),
        "uncovered_obligations": result.get("uncovered_obligations"),
        "missing_entities": result.get("missing_entities"),
        "scaffold_mode": result.get("scaffold_mode"),
        "coverage_pack": coverage_pack,
        "per_obligation_top": _per_obligation_top(coverage_pack),
        "warnings": result.get("warnings"),
    }
    if result.get("scaffold_mode"):
        ledger.progress["scaffold_mode"] = True


class PlanningToolExecutor:
    """Execute planning tools against assembler + intelligence repo."""

    def __init__(
        self,
        *,
        assembler: Any,
        repo: Any | None,
        query_service: Any | None = None,
    ) -> None:
        self._assembler = assembler
        self._repo = repo
        self._query = query_service or getattr(assembler, "_query", None)

    async def planning_assemble(
        self,
        *,
        user_id: Any,
        project_id: Any,
        ledger: Any,
        db_session: Any | None = None,
        query: str | None = None,
    ) -> dict[str, Any]:
        from app.config import settings as cfg

        q = (query or merged_assemble_query(ledger) or build_search_query(ledger) or ledger.original_request or "").strip()
        if self._assembler is None:
            return {"query": q, "symbols": [], "confidence": 0.0, "pack_excerpt": ""}

        wall_ms = max(
            int(getattr(cfg, "planning_retrieval_wall_ms", 25000) or 25000),
            int(getattr(cfg, "retrieval_wall_ms", 20000) or 20000),
        )
        self_correct = bool(getattr(cfg, "planning_self_correct", True))
        expand_concepts = bool(getattr(cfg, "planning_expand_concepts", False))
        use_orchestrator = bool(getattr(cfg, "planning_use_orchestrator", True))

        assembled = None
        partial = False
        try:
            assembled = await asyncio.wait_for(
                self._assembler.assemble(
                    user_id=user_id,
                    project_id=project_id,
                    query=q,
                    db_session=db_session,
                    limit=_SEARCH_LIMIT,
                    include_work=False,
                    include_memory=False,
                    self_correct=self_correct,
                    expand_concepts=expand_concepts,
                    repo_meta_hint=ledger.original_request or q,
                    use_orchestrator=use_orchestrator,
                ),
                timeout=max(5.0, wall_ms / 1000.0),
            )
        except asyncio.TimeoutError:
            logger.warning("planning_tools.search_timeout", query=q[:120], wall_ms=wall_ms)
            partial = True
            cached = ledger.progress.get("_partial_assembled")
            if cached is not None:
                assembled = cached
            else:
                return {
                    "query": q,
                    "symbols": [],
                    "confidence": 0.0,
                    "pack_excerpt": "",
                    "error": "retrieval_timeout",
                }
        except Exception as exc:
            logger.warning("planning_tools.search_failed", error=str(exc))
            return {"query": q, "symbols": [], "confidence": 0.0, "pack_excerpt": "", "error": str(exc)}

        if assembled is not None and hasattr(assembled, "symbols") and assembled.symbols:
            ledger.progress["_partial_assembled"] = assembled

        result = _pack_assembled_result(query=q, assembled=assembled, partial=partial)
        _store_retrieval_meta(ledger, result)
        return result

    async def search_codebase(
        self,
        *,
        user_id: Any,
        project_id: Any,
        ledger: Any,
        db_session: Any | None = None,
        query: str | None = None,
    ) -> dict[str, Any]:
        cache_key = _assemble_cache_key(project_id, ledger)
        if not query:
            cached = _assemble_cache.get(cache_key)
            if cached is not None:
                return dict(cached)

        result = await self.planning_assemble(
            user_id=user_id,
            project_id=project_id,
            ledger=ledger,
            db_session=db_session,
            query=query,
        )

        if not query and result.get("symbols"):
            _assemble_cache[cache_key] = result

        _sync_retrieval_blocked(ledger, result)
        return result

    async def deepen_search(
        self,
        *,
        user_id: Any,
        project_id: Any,
        ledger: Any,
        db_session: Any | None = None,
    ) -> dict[str, Any] | None:
        """Re-assemble using uncovered obligations / missing entities from last retrieval."""
        from app.context.obligations import sanitize_search_terms
        from app.intelligence.iterative_retrieval import build_expansion_queries, merge_iterative_hits

        meta = ledger.progress.get("retrieval_meta") or {}
        prior = ledger.progress.get("tool_search") or {}
        prior_symbols = list(prior.get("symbols") or [])

        expansions: list[str] = []
        for u in meta.get("uncovered_obligations") or []:
            if isinstance(u, dict):
                desc = str(u.get("description") or u.get("id") or "")
                if desc:
                    expansions.append(desc)
        for ent in meta.get("missing_entities") or []:
            if ent:
                expansions.append(str(ent))
        reflection = str(ledger.progress.get("reflection") or "")
        if reflection and "Gates failed" in reflection:
            expansions.append(reflection.replace("Gates failed:", "").strip())

        expansions = sanitize_search_terms(expansions, limit=4) or expansions[:4]
        if not expansions and prior_symbols:
            expansions = build_expansion_queries(
                prior_symbols,
                original_query=ledger.original_request or "",
                limit=3,
                missing_entities=list(meta.get("missing_entities") or []),
            )

        if not expansions:
            return None

        deepen_q = expansions[0]
        deepen = await self.planning_assemble(
            user_id=user_id,
            project_id=project_id,
            ledger=ledger,
            db_session=db_session,
            query=deepen_q,
        )
        if prior_symbols and deepen.get("symbols"):
            merged = merge_iterative_hits(
                prior_symbols,
                deepen.get("symbols") or [],
                limit=_SEARCH_LIMIT * 2,
                secondary_boost=0.95,
            )
            deepen["symbols"] = [_symbol_row(s) if "file_path" in s else s for s in merged[: _SEARCH_LIMIT]]
            deepen["confidence"] = max(
                float(prior.get("confidence") or 0),
                float(deepen.get("confidence") or 0),
            )
        ledger.progress["tool_search"] = deepen
        _store_retrieval_meta(ledger, deepen)
        _sync_retrieval_blocked(ledger, deepen)
        return deepen

    def get_file_symbols(
        self,
        *,
        project_id: str,
        path: str,
        limit: int = 40,
    ) -> dict[str, Any]:
        n = _norm(path)
        if not n or self._repo is None or not hasattr(self._repo, "list_symbols_in_file"):
            return {"path": n, "symbols": []}
        try:
            rows = self._repo.list_symbols_in_file(project_id, n, limit=limit) or []
        except Exception as exc:
            logger.warning("planning_tools.file_symbols_failed", path=n, error=str(exc))
            return {"path": n, "symbols": [], "error": str(exc)}
        out = []
        for row in rows:
            out.append(
                {
                    "name": row.get("qualified_name") or row.get("name"),
                    "kind": row.get("kind"),
                    "summary": (row.get("summary") or "")[:200],
                    "start_line": row.get("start_line"),
                    "end_line": row.get("end_line"),
                    "symbol_id": row.get("symbol_id"),
                }
            )
        return {"path": n, "symbols": out}

    async def get_symbol_summaries(
        self,
        *,
        project_id: str,
        paths: list[str] | None = None,
        symbol_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        results: list[dict[str, Any]] = []
        pid = str(project_id)

        async def one_path(path: str) -> None:
            data = self.get_file_symbols(project_id=pid, path=path, limit=20)
            results.append({"path": path, "symbols": data.get("symbols") or []})

        async def one_sid(sid: str) -> None:
            if self._repo is None or not hasattr(self._repo, "get_symbol"):
                return
            try:
                row = self._repo.get_symbol(pid, sid)
            except Exception:
                row = None
            if row:
                results.append(
                    {
                        "symbol_id": sid,
                        "file_path": row.get("file_path"),
                        "name": row.get("qualified_name") or row.get("name"),
                        "summary": (row.get("summary") or "")[:200],
                        "file_role": row.get("file_role") or "",
                    }
                )

        tasks: list[Any] = []
        for p in (paths or [])[:12]:
            tasks.append(one_path(_norm(p)))
        for sid in (symbol_ids or [])[:12]:
            tasks.append(one_sid(str(sid)))
        if tasks:
            await asyncio.gather(*tasks)
        return {"summaries": results}

    def get_import_neighbors(
        self,
        *,
        project_id: str,
        path: str | None = None,
        symbol_id: str | None = None,
    ) -> dict[str, Any]:
        pid = str(project_id)
        if self._repo is None:
            return {"imports": [], "importers": []}
        imports: list[dict[str, Any]] = []
        importers: list[dict[str, Any]] = []
        sid = symbol_id
        if not sid and path and hasattr(self._repo, "list_symbols_in_file"):
            try:
                rows = self._repo.list_symbols_in_file(pid, _norm(path), limit=5) or []
                sid = str(rows[0].get("symbol_id") or "") if rows else None
            except Exception:
                sid = None
        if sid and hasattr(self._repo, "get_symbol_context"):
            try:
                ctx = self._repo.get_symbol_context(pid, sid, hops=1) or {}
                for row in (ctx.get("imports") or ctx.get("dependencies") or [])[:15]:
                    imports.append(
                        {
                            "file_path": row.get("file_path"),
                            "name": row.get("qualified_name") or row.get("name"),
                        }
                    )
                for row in (ctx.get("importers") or ctx.get("dependents") or [])[:15]:
                    importers.append(
                        {
                            "file_path": row.get("file_path"),
                            "name": row.get("qualified_name") or row.get("name"),
                        }
                    )
            except Exception as exc:
                logger.warning("planning_tools.neighbors_failed", error=str(exc))
        return {"path": path, "symbol_id": sid, "imports": imports, "importers": importers}

    async def run_initial_tools(
        self,
        *,
        user_id: Any,
        project_id: Any,
        ledger: Any,
        db_session: Any | None = None,
        on_status: Any | None = None,
    ) -> dict[str, Any]:
        """Default tool bundle: search + summaries for top hits."""
        search = await self.search_codebase(
            user_id=user_id,
            project_id=project_id,
            ledger=ledger,
            db_session=db_session,
        )
        paths = []
        for sym in search.get("symbols") or []:
            p = _norm(str(sym.get("file_path") or ""))
            if p and p not in paths:
                paths.append(p)
        if on_status is not None:
            await on_status("summarizing")
        summaries = await self.get_symbol_summaries(project_id=str(project_id), paths=paths[:8])
        ledger.progress["tool_search"] = search
        ledger.progress["tool_summaries"] = summaries
        skeletons = [skeleton_from_hit(sym) for sym in (search.get("symbols") or [])[:12]]
        ledger.progress["skeletons"] = skeletons
        ledger.progress["seeds"] = search.get("symbols") or []
        return {"search_codebase": search, "get_symbol_summaries": summaries}

    async def execute_tool_call(
        self,
        name: str,
        args: dict[str, Any],
        *,
        user_id: Any,
        project_id: Any,
        ledger: Any,
        db_session: Any | None = None,
    ) -> dict[str, Any]:
        n = (name or "").strip()
        if n == "search_codebase":
            return await self.search_codebase(
                user_id=user_id,
                project_id=project_id,
                ledger=ledger,
                db_session=db_session,
                query=str(args.get("query") or ""),
            )
        if n == "get_file_symbols":
            return self.get_file_symbols(
                project_id=str(project_id),
                path=str(args.get("path") or ""),
            )
        if n == "get_symbol_summaries":
            return await self.get_symbol_summaries(
                project_id=str(project_id),
                paths=list(args.get("paths") or []),
                symbol_ids=list(args.get("symbol_ids") or []),
            )
        if n == "get_import_neighbors":
            return self.get_import_neighbors(
                project_id=str(project_id),
                path=str(args.get("path") or "") or None,
                symbol_id=str(args.get("symbol_id") or "") or None,
            )
        return {"error": f"unknown tool {n}"}
