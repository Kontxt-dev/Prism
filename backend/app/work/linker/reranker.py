"""Issue localization reranker using LLM or BM25."""

from __future__ import annotations

import re
from typing import Any

from app.core.logging import get_logger
from app.infrastructure.llm_gateway import get_llm_gateway
from app.observability.usage_context import OP_WORK_LINK_RERANK, usage_scope

logger = get_logger(__name__)


class IssueLocalizationReranker:
    """Rerank code targets for issue localization (SweRank-style)."""

    def __init__(self, use_llm: bool = False) -> None:
        """Initialize reranker.
        
        Args:
            use_llm: If True, use LLM for reranking; otherwise use BM25
        """
        self._use_llm = use_llm

    async def rerank(
        self,
        query: str,
        candidates: list[dict[str, Any]],
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        """Rerank candidates by relevance to query.
        
        Args:
            query: Work item title + requirements
            candidates: Code targets from linker
            limit: Number of top results to return
            
        Returns:
            Reranked list of candidates
        """
        if not candidates:
            return []
        
        if self._use_llm:
            return await self._rerank_with_llm(query, candidates, limit)
        else:
            return self._rerank_with_bm25(query, candidates, limit)

    async def _rerank_with_llm(
        self,
        query: str,
        candidates: list[dict[str, Any]],
        limit: int,
    ) -> list[dict[str, Any]]:
        """Rerank using LLM."""
        gateway = get_llm_gateway()
        if not gateway.is_configured():
            logger.warning("reranker.llm_not_configured")
            return candidates[:limit]
        
        # Build prompt with candidates
        candidate_text = "\n".join(
            f"{i+1}. {c.get('file_path', 'unknown')} "
            f"(reason: {c.get('reason', 'linked')})"
            for i, c in enumerate(candidates[:30])  # Max 30 for LLM context
        )
        
        prompt = f"""You are an expert at code localization. Given a work item and a list of potentially relevant files, rank which files are MOST relevant to implement or debug the issue.

Work item: {query}

Candidate files:
{candidate_text}

Task: Return ONLY the numbers of the top {min(limit, len(candidates))} most relevant files, in order of relevance (most relevant first). Format: comma-separated numbers like "3,1,7,2"

Response:"""
        
        try:
            with usage_scope(operation=OP_WORK_LINK_RERANK):
                response = await gateway.complete(
                    prompt, max_tokens=100, temperature=0.1
                )
            response_text = response.strip()
            
            # Parse response: "3,1,7,2" -> [3, 1, 7, 2]
            numbers = []
            for part in re.findall(r'\d+', response_text):
                idx = int(part) - 1  # Convert to 0-indexed
                if 0 <= idx < len(candidates):
                    numbers.append(idx)
            
            # Reorder candidates
            reranked = [candidates[i] for i in numbers if i < len(candidates)]
            
            # Add remaining candidates that weren't ranked
            seen_indices = set(numbers)
            for i, cand in enumerate(candidates):
                if i not in seen_indices:
                    reranked.append(cand)
            
            return reranked[:limit]
            
        except Exception as exc:
            logger.warning("reranker.llm_failed", error=str(exc))
            return candidates[:limit]

    def _rerank_with_bm25(
        self,
        query: str,
        candidates: list[dict[str, Any]],
        limit: int,
    ) -> list[dict[str, Any]]:
        """Rerank using BM25-like scoring on file paths and reasons."""
        # Extract terms from query
        query_terms = set(self._tokenize(query.lower()))
        
        # Score each candidate
        scored = []
        for cand in candidates:
            file_path = cand.get("file_path", "")
            reason = cand.get("reason", "")
            summary = cand.get("summary", "")
            
            # Tokenize candidate text
            doc_text = f"{file_path} {reason} {summary}".lower()
            doc_terms = self._tokenize(doc_text)
            
            # BM25-like scoring: term frequency with diminishing returns
            score = 0.0
            for term in query_terms:
                tf = doc_terms.count(term)
                if tf > 0:
                    # BM25 formula: (tf * (k1 + 1)) / (tf + k1)
                    k1 = 1.5
                    score += (tf * (k1 + 1)) / (tf + k1)
            
            # Boost if file name contains query terms
            file_name = file_path.split("/")[-1].lower()
            for term in query_terms:
                if term in file_name:
                    score += 2.0  # Filename match bonus
            
            # Preserve original confidence as secondary sort
            original_conf = cand.get("confidence", 0.5)
            scored.append((score + original_conf * 0.1, cand))
        
        # Sort by score descending
        scored.sort(key=lambda x: x[0], reverse=True)
        
        return [cand for _, cand in scored[:limit]]

    def _tokenize(self, text: str) -> list[str]:
        """Simple tokenization: split on non-alphanumeric, lowercase."""
        return [
            token.strip()
            for token in re.split(r'[^a-z0-9]+', text.lower())
            if len(token.strip()) > 2  # Skip very short tokens
        ]
