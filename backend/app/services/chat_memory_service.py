from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.db.models.chatbot_session import ChatbotSession
from app.db.models.memory_fact import MemoryFact
from app.infrastructure.llm_gateway import get_llm_gateway
from app.observability.usage_context import OP_CHAT_MEMORY, usage_scope
from app.infrastructure.qdrant_client import VectorStore
from app.intelligence.embedder import embed_chat_memory_texts_async

logger = get_logger(__name__)

DOC_TYPE = "chat_memory"
FACT_DOC_TYPE = "memory_fact"
_MAX_CONTEXT_SYMBOLS_IN_TEXT = 10

_BAD_FACT_NEEDLES = (
    "evidence is insufficient",
    "does not contain enough",
    "unknown from index",
    "based only on the provided",
    "based on the provided prism",
    "partially observable",
    "i don't have enough",
    "cannot determine from",
    "prism evidence does not",
)


def _fact_text_is_durable(text: str | None, *, file_path: str | None = None) -> bool:
    """Reject essay dumps and fail-loud residue from durable memory facts."""
    cleaned = " ".join((text or "").split()).strip()
    if len(cleaned) < 12:
        return False
    lower = cleaned.lower()
    if any(n in lower for n in _BAD_FACT_NEEDLES):
        return False
    # Uncited long multi-sentence answers are episode dumps, not facts.
    if not file_path and (len(cleaned) > 280 or cleaned.count(".") >= 3):
        return False
    if len(cleaned) > 400:
        return False
    return True


def build_memory_text(
    query_text: str,
    retrieved_context: dict[str, Any] | None,
    response_summary: str | None,
) -> str:
    """Compose one embeddable text per session."""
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
    """Semantic + structured memory for chatbot sessions.

    Vector index is additive to Postgres episodes/facts. Failures here must
    never block session completion.
    """

    def __init__(
        self,
        vector_store: VectorStore | None,
        *,
        db: AsyncSession | None = None,
    ) -> None:
        self._store = vector_store
        self._db = db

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
        except Exception as exc:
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
            limit=max(limit * 3, 15),
            doc_type=DOC_TYPE,
        )
        results = []
        for hit in hits:
            payload = hit["payload"]
            if payload.get("user_id") != str(user_id):
                continue
            ctx = payload.get("retrieved_context") or {}
            if isinstance(ctx, dict):
                conf = ctx.get("confidence")
                answerability = ctx.get("answerability") or {}
                # Skip fail-loud / low-quality episodes so they cannot pollute packs.
                if isinstance(conf, (int, float)) and float(conf) < 0.45:
                    continue
                if answerability.get("answerable") is False:
                    continue
                instructions = str(ctx.get("instructions") or "").upper()
                if "EVIDENCE IS INSUFFICIENT" in instructions:
                    continue
            summary = str(payload.get("response_summary") or "")
            if any(
                n in summary.lower()
                for n in (
                    "evidence is insufficient",
                    "does not contain enough",
                    "unknown from index",
                    "based only on the provided",
                    "partially observable",
                )
            ):
                continue
            results.append(
                {
                    "kind": "episode",
                    "session_id": hit["id"],
                    "score": hit["score"],
                    "provider": payload.get("provider"),
                    "query_text": payload.get("query_text"),
                    # Do not return full prior answers / bulky context payloads.
                    "retrieved_context": {
                        "confidence": (ctx.get("confidence") if isinstance(ctx, dict) else None),
                        "answerability": (
                            {
                                "answerable": (ctx.get("answerability") or {}).get("answerable")
                            }
                            if isinstance(ctx, dict)
                            else None
                        ),
                    },
                    "response_summary": (summary[:220] if summary else None),
                    "completed_at": payload.get("completed_at"),
                }
            )
            if len(results) >= limit:
                break
        return results

    async def search_facts(
        self,
        *,
        user_id: UUID,
        project_id: UUID,
        query: str,
        limit: int = 5,
    ) -> list[dict[str, Any]]:
        """Hybrid: active Postgres facts filtered by simple token overlap + optional vectors."""
        if self._db is None:
            return []
        try:
            stmt = (
                select(MemoryFact)
                .where(
                    MemoryFact.user_id == user_id,
                    MemoryFact.project_id == project_id,
                    MemoryFact.status == "active",
                )
                .order_by(MemoryFact.created_at.desc())
                .limit(50)
            )
            rows = (await self._db.execute(stmt)).scalars().all()
            tokens = {t.lower() for t in re.findall(r"[a-zA-Z0-9_]{3,}", query or "")}
            scored: list[tuple[float, MemoryFact]] = []
            for row in rows:
                text = (row.fact_text or "").lower()
                if not tokens:
                    scored.append((0.15, row))
                    continue
                overlap = sum(1 for t in tokens if t in text)
                score = overlap / max(1, len(tokens))
                if row.file_path and any(t in (row.file_path or "").lower() for t in tokens):
                    score += 0.3
                scored.append((score, row))
            scored.sort(key=lambda x: x[0], reverse=True)
            out = []
            for score, row in scored[: max(limit * 3, 9)]:
                if tokens and score <= 0:
                    continue
                if not _fact_text_is_durable(row.fact_text, file_path=row.file_path):
                    continue
                out.append(
                    {
                        "kind": "fact",
                        "fact_id": str(row.id),
                        "fact_text": row.fact_text,
                        "text": row.fact_text,
                        "provider": row.provider,
                        "file_path": row.file_path,
                        "symbol_name": row.symbol_name,
                        "session_id": str(row.session_id) if row.session_id else None,
                        "score": round(float(score), 3),
                        "completed_at": row.created_at.isoformat() if row.created_at else None,
                    }
                )
                if len(out) >= limit:
                    break
            return out
        except Exception as exc:
            logger.warning("chat_memory.search_facts_failed", error=str(exc))
            return []

    async def list_facts_for_session(self, session_id: UUID) -> list[dict[str, Any]]:
        if self._db is None:
            return []
        stmt = select(MemoryFact).where(MemoryFact.session_id == session_id)
        rows = (await self._db.execute(stmt)).scalars().all()
        return [
            {
                "id": str(r.id),
                "fact_text": r.fact_text,
                "file_path": r.file_path,
                "symbol_name": r.symbol_name,
                "status": r.status,
                "provider": r.provider,
                "importance": r.importance,
            }
            for r in rows
        ]

    async def remember_fact(
        self,
        *,
        user_id: UUID,
        project_id: UUID,
        text: str,
        provider: str = "mcp",
        file_path: str | None = None,
        session_id: UUID | None = None,
    ) -> dict[str, Any]:
        if self._db is None:
            return {"ok": False, "error": "db_unavailable"}
        now = datetime.now(UTC)
        if not _fact_text_is_durable(text.strip(), file_path=file_path):
            return {"ok": False, "error": "fact_rejected_quality"}
        fact = MemoryFact(
            user_id=user_id,
            project_id=project_id,
            session_id=session_id,
            provider=provider,
            fact_text=text.strip(),
            file_path=file_path,
            status="active",
            valid_at=now,
            importance="normal",
        )
        self._db.add(fact)
        await self._db.flush()
        await self._index_fact_vector(fact)
        return {"ok": True, "fact_id": str(fact.id), "fact_text": fact.fact_text}

    async def extract_and_store_facts(self, session: ChatbotSession) -> None:
        """Best-effort LLM extraction of 1–5 durable facts from a completed episode."""
        if self._db is None or not session.response_summary:
            return
        ctx = session.retrieved_context if isinstance(session.retrieved_context, dict) else {}
        confidence = ctx.get("confidence")
        answerability = ctx.get("answerability") or {}
        # Never promote fail-loud / low-confidence answers into durable memory.
        if isinstance(confidence, (int, float)) and float(confidence) < 0.45:
            logger.info(
                "chat_memory.facts_skipped_low_confidence",
                session_id=str(session.id),
                confidence=confidence,
            )
            return
        if answerability.get("answerable") is False:
            logger.info(
                "chat_memory.facts_skipped_unanswerable",
                session_id=str(session.id),
            )
            return
        summary_l = (session.response_summary or "").lower()
        if any(
            n in summary_l
            for n in (
                "evidence is insufficient",
                "does not contain enough",
                "unknown from index",
                "based only on the provided",
                "partially observable",
            )
        ):
            return
        try:
            facts = await _extract_facts_via_llm(
                query=session.query_text,
                answer=session.response_summary,
                retrieved_context=session.retrieved_context or {},
            )
            # Never fall back to storing the full prior answer as a "fact".
            if not facts:
                logger.info(
                    "chat_memory.facts_skipped_empty_extract",
                    session_id=str(session.id),
                )
                return

            now = datetime.now(UTC)
            stored = 0
            for item in facts[:5]:
                text = (item.get("fact_text") or "").strip()
                file_path = item.get("file_path")
                if not _fact_text_is_durable(text, file_path=file_path):
                    continue
                # Invalidate near-duplicates (simple containment).
                await self._invalidate_similar(
                    user_id=session.user_id,
                    project_id=session.project_id,
                    new_text=text,
                )
                fact = MemoryFact(
                    user_id=session.user_id,
                    project_id=session.project_id,
                    session_id=session.id,
                    provider=session.provider,
                    fact_text=text[:400],
                    file_path=file_path,
                    symbol_name=item.get("symbol_name"),
                    status="active",
                    valid_at=now,
                    importance=item.get("importance") or "normal",
                )
                self._db.add(fact)
                await self._db.flush()
                await self._index_fact_vector(fact)
                stored += 1
            logger.info(
                "chat_memory.facts_extracted",
                session_id=str(session.id),
                count=stored,
            )
        except Exception as exc:
            logger.warning(
                "chat_memory.extract_failed",
                session_id=str(session.id),
                error=str(exc),
            )

    async def consolidate_facts(
        self,
        *,
        user_id: UUID,
        project_id: UUID,
        limit: int = 200,
    ) -> dict[str, Any]:
        """Decay/merge simple duplicates for a project (Phase 5 consolidation)."""
        if self._db is None:
            return {"merged": 0, "invalidated": 0}
        stmt = (
            select(MemoryFact)
            .where(
                MemoryFact.user_id == user_id,
                MemoryFact.project_id == project_id,
                MemoryFact.status == "active",
            )
            .order_by(MemoryFact.created_at.asc())
            .limit(limit)
        )
        rows = list((await self._db.execute(stmt)).scalars().all())
        invalidated = 0
        seen_norm: dict[str, MemoryFact] = {}
        now = datetime.now(UTC)
        for row in rows:
            # Purge poisoned facts (essay dumps / fail-loud residue) stored
            # before the durable-fact quality gate existed.
            if not _fact_text_is_durable(row.fact_text, file_path=row.file_path):
                row.status = "invalid"
                row.invalid_at = now
                invalidated += 1
                continue
            key = re.sub(r"\s+", " ", (row.fact_text or "").strip().lower())[:180]
            prev = seen_norm.get(key)
            if prev is None:
                seen_norm[key] = row
                continue
            row.status = "invalid"
            row.invalid_at = now
            invalidated += 1
        await self._db.flush()
        return {"merged": 0, "invalidated": invalidated, "active": len(seen_norm)}

    async def _invalidate_similar(
        self,
        *,
        user_id: UUID,
        project_id: UUID,
        new_text: str,
    ) -> None:
        if self._db is None:
            return
        stmt = (
            select(MemoryFact)
            .where(
                MemoryFact.user_id == user_id,
                MemoryFact.project_id == project_id,
                MemoryFact.status == "active",
            )
            .order_by(MemoryFact.created_at.desc())
            .limit(30)
        )
        rows = (await self._db.execute(stmt)).scalars().all()
        new_l = new_text.lower()
        now = datetime.now(UTC)
        for row in rows:
            old = (row.fact_text or "").lower()
            if old == new_l or (old in new_l and len(old) > 40) or (new_l in old and len(new_l) > 40):
                row.status = "invalid"
                row.invalid_at = now

    async def _index_fact_vector(self, fact: MemoryFact) -> None:
        if self._store is None:
            return
        try:
            vectors = await embed_chat_memory_texts_async([fact.fact_text])
            if not vectors:
                return
            payload = {
                "doc_type": FACT_DOC_TYPE,
                "user_id": str(fact.user_id),
                "provider": fact.provider,
                "fact_text": fact.fact_text,
                "file_path": fact.file_path,
                "session_id": str(fact.session_id) if fact.session_id else None,
            }
            self._store.upsert_vectors(
                project_id=fact.project_id,
                points=[(str(fact.id), vectors[0], payload)],
            )
        except Exception as exc:
            logger.warning("chat_memory.fact_embed_failed", error=str(exc))


async def _extract_facts_via_llm(
    *,
    query: str,
    answer: str,
    retrieved_context: dict[str, Any],
) -> list[dict[str, Any]]:
    paths = []
    for s in (retrieved_context.get("symbols") or [])[:8]:
        if s.get("file_path"):
            paths.append(s["file_path"])
    prompt = (
        "Extract 1 to 5 durable engineering facts from this Q&A for a knowledge base.\n"
        "Return ONLY a JSON array of objects with keys: fact_text, file_path, symbol_name, importance.\n"
        "fact_text must be a single precise sentence. Prefer citing real file paths from context.\n"
        "importance is one of: normal, high.\n"
        f"Question: {query[:500]}\n"
        f"Answer: {answer[:2500]}\n"
        f"Known files: {', '.join(paths) or 'none'}\n"
    )
    gateway = get_llm_gateway()
    with usage_scope(operation=OP_CHAT_MEMORY):
        raw = await gateway.complete(prompt)
    if not raw:
        return []
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\[[\s\S]*\]", text)
        if not match:
            return []
        try:
            data = json.loads(match.group(0))
        except json.JSONDecodeError:
            return []
    if not isinstance(data, list):
        return []
    out: list[dict[str, Any]] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        ft = str(item.get("fact_text") or "").strip()
        if not ft:
            continue
        out.append(
            {
                "fact_text": ft,
                "file_path": item.get("file_path"),
                "symbol_name": item.get("symbol_name"),
                "importance": item.get("importance") or "normal",
            }
        )
    return out
