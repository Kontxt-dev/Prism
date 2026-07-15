from __future__ import annotations

from typing import Any
from uuid import UUID

from app.intelligence.dependencies import get_intelligence_repository
from app.intelligence.embedder import embed_texts_async
from app.infrastructure.qdrant_client import get_vector_store


class CodePatternRetriever:
    """Find similar code implementations in the repo for thin-ticket reconstruction."""

    def __init__(self) -> None:
        self._intelligence = get_intelligence_repository()

    async def find_similar_patterns(
        self,
        project_id: UUID,
        *,
        query_text: str,
        components: list[str] | None = None,
        limit: int = 5,
    ) -> list[dict[str, Any]]:
        if not query_text.strip():
            return []

        pid = str(project_id)
        hits: list[dict[str, Any]] = []

        lexical = self._intelligence.search_fts(pid, query_text, limit=limit)
        for rank, row in enumerate(lexical, start=1):
            hits.append(
                {
                    "symbol_id": row["symbol_id"],
                    "qualified_name": row.get("qualified_name"),
                    "file_path": row.get("file_path"),
                    "confidence": max(0.5, 0.78 - (rank - 1) * 0.06),
                    "source": "pattern_lexical",
                    "pattern_type": "similar_implementation",
                }
            )

        if components:
            for component in components[:3]:
                domain_hits = self._intelligence.search_fts(pid, component, limit=3)
                for row in domain_hits:
                    hits.append(
                        {
                            "symbol_id": row["symbol_id"],
                            "qualified_name": row.get("qualified_name"),
                            "file_path": row.get("file_path"),
                            "confidence": 0.62,
                            "source": "pattern_domain",
                            "pattern_type": "domain_match",
                            "matched_component": component,
                        }
                    )

        vector_store = get_vector_store()
        if vector_store is not None:
            vectors = await embed_texts_async([query_text])
            if vectors and vectors[0]:
                vector_hits = vector_store.search(
                    project_id=project_id,
                    query_vector=vectors[0],
                    limit=limit,
                    doc_type="code_symbol",
                )
                if not vector_hits:
                    vector_hits = vector_store.search(
                        project_id=project_id,
                        query_vector=vectors[0],
                        limit=limit,
                    )
                for rank, (symbol_id, score) in enumerate(vector_hits, start=1):
                    row = self._intelligence.get_symbol(pid, symbol_id)
                    if not row:
                        continue
                    hits.append(
                        {
                            "symbol_id": symbol_id,
                            "qualified_name": row.get("qualified_name"),
                            "file_path": row.get("file_path"),
                            "confidence": min(0.88, max(0.55, float(score))),
                            "source": "pattern_semantic",
                            "pattern_type": "similar_implementation",
                            "vector_score": score,
                            "rank": rank,
                        }
                    )

        return self._dedupe(hits)[:limit]

    def _dedupe(self, hits: list[dict[str, Any]]) -> list[dict[str, Any]]:
        best: dict[str, dict[str, Any]] = {}
        for hit in hits:
            key = hit.get("symbol_id") or hit.get("file_path") or ""
            if not key:
                continue
            if key not in best or hit["confidence"] > best[key]["confidence"]:
                best[key] = hit
        return sorted(best.values(), key=lambda h: h["confidence"], reverse=True)
