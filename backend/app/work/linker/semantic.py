from __future__ import annotations

from typing import Any
from uuid import UUID

from app.intelligence.embedder import embed_texts_async
from app.intelligence.repository import IntelligenceRepository
from app.infrastructure.qdrant_client import get_vector_store


class SemanticLinker:
    def __init__(self, intelligence_repo: IntelligenceRepository) -> None:
        self._repo = intelligence_repo

    async def build_links(
        self,
        *,
        project_id: UUID,
        query_text: str,
        limit: int = 8,
    ) -> list[dict[str, Any]]:
        if not query_text.strip():
            return []

        pid = str(project_id)
        lexical = self._repo.search_fts(pid, query_text, limit=limit)
        links: list[dict[str, Any]] = []
        for rank, row in enumerate(lexical, start=1):
            score = max(0.55, 0.8 - (rank - 1) * 0.05)
            links.append(
                {
                    "to_target_type": "code_symbol",
                    "to_target_id": row["symbol_id"],
                    "relation_type": "implements",
                    "confidence": score,
                    "source": "semantic",
                    "evidence": {
                        "qualified_name": row.get("qualified_name"),
                        "file_path": row.get("file_path"),
                        "rank": rank,
                    },
                }
            )

        vector_store = get_vector_store()
        if vector_store is not None:
            vectors = await embed_texts_async([query_text])
            if vectors and vectors[0]:
                hits = vector_store.search(
                    project_id=project_id,
                    query_vector=vectors[0],
                    limit=limit,
                    doc_type="code_symbol",
                )
                if not hits:
                    hits = vector_store.search(
                        project_id=project_id,
                        query_vector=vectors[0],
                        limit=limit,
                    )
                for rank, (symbol_id, q_score) in enumerate(hits, start=1):
                    row = self._repo.get_symbol(pid, symbol_id)
                    if not row:
                        continue
                    confidence = min(0.85, max(0.55, float(q_score)))
                    links.append(
                        {
                            "to_target_type": "code_symbol",
                            "to_target_id": symbol_id,
                            "relation_type": "implements",
                            "confidence": confidence,
                            "source": "semantic",
                            "evidence": {
                                "qualified_name": row.get("qualified_name"),
                                "file_path": row.get("file_path"),
                                "vector_score": q_score,
                                "rank": rank,
                            },
                        }
                    )
        return self._dedupe(links)[:limit]

    def _dedupe(self, links: list[dict[str, Any]]) -> list[dict[str, Any]]:
        seen: set[str] = set()
        out: list[dict[str, Any]] = []
        for link in sorted(links, key=lambda x: x["confidence"], reverse=True):
            key = f"{link['to_target_type']}:{link['to_target_id']}"
            if key in seen:
                continue
            seen.add(key)
            out.append(link)
        return out
