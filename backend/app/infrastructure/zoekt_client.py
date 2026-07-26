from __future__ import annotations

from dataclasses import dataclass

import httpx

from app.config import settings
from app.core.logging import get_logger

logger = get_logger(__name__)


@dataclass(slots=True)
class ZoektMatch:
    file_path: str
    line: int
    preview: str | None
    score: float


class ZoektClient:
    def __init__(self, base_url: str, *, timeout_sec: int = 5, client: httpx.AsyncClient | None = None) -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout_sec
        self._client = client

    async def search(self, query: str, *, limit: int = 20, repo_filter: str | None = None) -> list[ZoektMatch]:
        if not query.strip():
            return []
        q = query.strip()
        if repo_filter:
            q = f"{repo_filter} {q}"
        payload = {
            "Q": q,
            "Opts": {"NumContextLines": settings.zoekt_num_context_lines, "ChunkMatches": False},
        }
        client = self._client or httpx.AsyncClient(base_url=self._base_url, timeout=self._timeout)
        should_close = self._client is None
        try:
            resp = await client.post("/api/search", json=payload)
            resp.raise_for_status()
            data = resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("zoekt.search_failed", error=str(exc))
            return []
        finally:
            if should_close:
                await client.aclose()

        result = data.get("Result") or {}
        file_matches = result.get("FileMatches") or result.get("Files") or []
        if not isinstance(file_matches, list):
            return []
        matches: list[ZoektMatch] = []
        for file_match in file_matches:
            if not isinstance(file_match, dict):
                continue
            file_name = str(file_match.get("FileName") or file_match.get("File") or "")
            if not file_name:
                continue
            for match in file_match.get("Matches") or []:
                if not isinstance(match, dict):
                    continue
                line_num = match.get("LineNum")
                if line_num is None:
                    continue
                preview = None
                fragments = match.get("Fragments") or []
                if fragments:
                    fragment = fragments[0]
                    if isinstance(fragment, dict):
                        preview = fragment.get("Line") or fragment.get("Match")
                matches.append(
                    ZoektMatch(
                        file_path=file_name,
                        line=int(line_num),
                        preview=str(preview) if preview is not None else None,
                        score=float(file_match.get("Score") or 1.0),
                    )
                )
                if len(matches) >= limit:
                    return matches
        return matches

    async def search_literals(
        self,
        terms: list[str],
        *,
        limit: int = 20,
        repo_filter: str | None = None,
    ) -> list[ZoektMatch]:
        """Search multiple exact/literal terms and merge unique matches."""
        from app.intelligence.query_literals import zoekt_literal_query

        merged: list[ZoektMatch] = []
        seen: set[tuple[str, int]] = set()
        per_term = max(3, limit // max(1, len(terms)))
        for term in terms:
            zq = zoekt_literal_query(term)
            if not zq:
                continue
            for match in await self.search(zq, limit=per_term, repo_filter=repo_filter):
                key = (match.file_path, match.line)
                if key in seen:
                    continue
                seen.add(key)
                merged.append(match)
                if len(merged) >= limit:
                    return merged
        return merged


_zoekt_client: ZoektClient | None = None


def get_zoekt_client() -> ZoektClient | None:
    global _zoekt_client
    if not settings.zoekt_enabled:
        return None
    if _zoekt_client is None:
        _zoekt_client = ZoektClient(settings.zoekt_url, timeout_sec=settings.zoekt_timeout_sec)
    return _zoekt_client


async def zoekt_healthcheck() -> bool:
    client = get_zoekt_client()
    if client is None:
        return False
    try:
        async with httpx.AsyncClient(base_url=client._base_url, timeout=client._timeout) as http_client:
            resp = await http_client.get("/api/search")
            return resp.status_code < 500
    except httpx.HTTPError:
        return False
