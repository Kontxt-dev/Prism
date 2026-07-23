from __future__ import annotations

from typing import Any
from uuid import UUID

from app.core.logging import get_logger
from app.db.models.chatbot_session import ChatbotSession
from app.infrastructure.qdrant_client import VectorStore
from app.intelligence.embedder import embed_chat_memory_texts_async

logger = get_logger(__name__)

DOC_TYPE = "chat_memory"
_MAX_CONTEXT_SYMBOLS_IN_TEXT = 10


def build_memory_text(
    query_text: str,
    retrieved_context: dict[str, Any] | None,
    response_summary: str | None,
) -> str:
    """Compose one embeddable text per session. Only this composed text is
    compacted for embedding quality — the full retrieved_context dict is
    still stored as-is in the point payload."""
    parts = [f"Query: {query_text}"]

    symbols = (retrieved_context or {}).get("symbols") or []
    if symbols:
        names = [
            s.get("qualified_name") or s.get("file_path") or ""
            for s in symbols[:_MAX_CONTEXT_SYMBOLS_IN_TEXT]
        ]
        names = [n for n in names if n]
        if names:
            parts.append("Context: " + ", ".join(names))

    if response_summary:
        parts.append(f"Answer: {response_summary}")

    return "\n".join(parts)


class ChatMemoryService:
    """Experimental semantic memory layer for chatbot sessions, additive to
    (never a replacement for) the Postgres chatbot_sessions table. A failure
    here must never block session completion — see index_session."""

    def __init__(self, vector_store: VectorStore | None) -> None:
        self._store = vector_store

    async def index_session(self, session: ChatbotSession) -> None:
        if self._store is None:
            return
        try:
            text = build_memory_text(
                session.query_text, session.retrieved_context, session.response_summary
            )
            vectors = await embed_chat_memory_texts_async([text])
            if not vectors:
                logger.warning("chat_memory.embed_empty", session_id=str(session.id))
                return
            payload = {
                "doc_type": DOC_TYPE,
                "user_id": str(session.user_id),
                "provider": session.provider,
                "query_text": session.query_text,
                "retrieved_context": session.retrieved_context,
                "response_summary": session.response_summary,
                "completed_at": session.completed_at.isoformat() if session.completed_at else None,
            }
            self._store.upsert_vectors(
                project_id=session.project_id,
                points=[(str(session.id), vectors[0], payload)],
            )
            logger.info("chat_memory.indexed", session_id=str(session.id))
        except Exception as exc:  # best-effort: never block session completion
            logger.warning("chat_memory.index_failed", session_id=str(session.id), error=str(exc))

    async def search(
        self,
        *,
        user_id: UUID,
        project_id: UUID,
        query: str,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        if self._store is None:
            return []
        vectors = await embed_chat_memory_texts_async([query])
        if not vectors:
            return []
        hits = self._store.search_with_payload(
            project_id=project_id,
            query_vector=vectors[0],
            limit=limit,
            doc_type=DOC_TYPE,
        )
        results = []
        for hit in hits:
            payload = hit["payload"]
            if payload.get("user_id") != str(user_id):
                continue
            results.append(
                {
                    "session_id": hit["id"],
                    "score": hit["score"],
                    "provider": payload.get("provider"),
                    "query_text": payload.get("query_text"),
                    "retrieved_context": payload.get("retrieved_context"),
                    "response_summary": payload.get("response_summary"),
                    "completed_at": payload.get("completed_at"),
                }
            )
        return results
