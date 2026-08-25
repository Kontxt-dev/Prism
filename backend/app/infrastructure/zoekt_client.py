from __future__ import annotations

import base64
import binascii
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
            parsed = _parse_file_match(file_match)
            for item in parsed:
                matches.append(item)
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


def _decode_zoekt_bytes(value: object) -> str | None:
    """Decode Zoekt JSON byte fields (often base64) into UTF-8 text."""
    if value is None:
        return None
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).decode("utf-8", errors="replace")
    if not isinstance(value, str):
        return str(value)
    text = value
    # Zoekt marshals []byte as standard base64 in JSON. Legacy mocks may be plain text.
    try:
        decoded = base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError):
        return text
    try:
        as_text = decoded.decode("utf-8")
    except UnicodeDecodeError:
        return text
    # Reject accidental decodes of short plain identifiers into binary-ish junk.
    if not as_text:
        return text
    printable = sum(1 for ch in as_text if ch.isprintable() or ch in "\n\r\t")
    if printable / len(as_text) < 0.85:
        return text
    return as_text


def _parse_file_match(file_match: object) -> list[ZoektMatch]:
    """Parse one Zoekt file hit.

    Current zoekt-webserver JSON uses ``Files`` + ``LineMatches`` with
    ``LineNumber`` / ``Line``. Older payloads used ``FileMatches`` + ``Matches``
    with ``LineNum`` / ``Fragments``. Accept both.
    """
    if not isinstance(file_match, dict):
        return []
    file_name = str(file_match.get("FileName") or file_match.get("File") or "")
    if not file_name:
        return []
    file_score = float(file_match.get("Score") or 1.0)
    # Prefer LineMatches (current API); fall back to Matches (legacy).
    line_hits = file_match.get("LineMatches") or file_match.get("Matches") or []
    if not isinstance(line_hits, list):
        return []
    out: list[ZoektMatch] = []
    for match in line_hits:
        if not isinstance(match, dict):
            continue
        line_num = match.get("LineNumber")
        if line_num is None:
            line_num = match.get("LineNum")
        if line_num is None:
            continue
        preview = _decode_zoekt_bytes(match.get("Line"))
        if preview is None:
            fragments = match.get("LineFragments") or match.get("Fragments") or []
            if fragments and isinstance(fragments[0], dict):
                fragment = fragments[0]
                preview = _decode_zoekt_bytes(fragment.get("Line") or fragment.get("Match"))
        out.append(
            ZoektMatch(
                file_path=file_name,
                line=int(line_num),
                preview=preview,
                score=float(match.get("Score") or file_score),
            )
        )
    return out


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
            resp = await http_client.post(
                "/api/search",
                json={"Q": "healthcheck", "Opts": {"NumContextLines": 0, "ChunkMatches": False}},
            )
            return resp.status_code < 500
    except httpx.HTTPError:
        return False
