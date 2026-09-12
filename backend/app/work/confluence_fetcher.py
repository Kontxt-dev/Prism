"""Fetch Confluence page content via Atlassian OAuth."""

from __future__ import annotations

import re
from typing import Any

import httpx

from app.core.logging import get_logger

logger = get_logger(__name__)

_CONFLUENCE_PAGE_ID_RE = re.compile(r"/pages/(\d+)", re.IGNORECASE)
_CONFLUENCE_PAGE_ID_QUERY_RE = re.compile(r"[?&]pageId=(\d+)", re.IGNORECASE)


def extract_confluence_page_id(url: str) -> str | None:
    if not url:
        return None
    match = _CONFLUENCE_PAGE_ID_RE.search(url)
    if match:
        return match.group(1)
    match = _CONFLUENCE_PAGE_ID_QUERY_RE.search(url)
    return match.group(1) if match else None


def extract_confluence_links(*texts: str) -> list[str]:
    pattern = re.compile(
        r"https?://[a-zA-Z0-9.-]+\.atlassian\.net/wiki/[^\s\])\"']+",
        re.IGNORECASE,
    )
    combined = " ".join(t for t in texts if t)
    return list(dict.fromkeys(pattern.findall(combined)))


def _storage_to_text(body: dict[str, Any] | None) -> str:
    if not body:
        return ""
    storage = body.get("storage") or {}
    raw = storage.get("value") or ""
    if not raw:
        return ""
    # Strip basic HTML tags from Confluence storage format.
    text = re.sub(r"<[^>]+>", " ", raw)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:12000]


class ConfluenceFetcher:
    def __init__(self, *, cloud_id: str, access_token: str) -> None:
        self._cloud_id = cloud_id
        self._token = access_token
        self._cache: dict[str, dict[str, Any]] = {}

    async def fetch_pages(self, urls: list[str]) -> list[dict[str, Any]]:
        unique_urls = list(dict.fromkeys(urls))
        pages: list[dict[str, Any]] = []
        async with httpx.AsyncClient(timeout=30) as client:
            for url in unique_urls[:8]:
                page_id = extract_confluence_page_id(url)
                if not page_id:
                    continue
                if page_id in self._cache:
                    pages.append(self._cache[page_id])
                    continue
                doc = await self._fetch_page(client, page_id, url)
                if doc:
                    self._cache[page_id] = doc
                    pages.append(doc)
        return pages

    async def _fetch_page(
        self,
        client: httpx.AsyncClient,
        page_id: str,
        url: str,
    ) -> dict[str, Any] | None:
        api_url = (
            f"https://api.atlassian.com/ex/confluence/{self._cloud_id}"
            f"/wiki/rest/api/content/{page_id}"
        )
        try:
            resp = await client.get(
                api_url,
                params={"expand": "body.storage,version"},
                headers={
                    "Authorization": f"Bearer {self._token}",
                    "Accept": "application/json",
                },
            )
            if resp.status_code == 403:
                logger.warning("confluence.fetch_forbidden", page_id=page_id)
                return {
                    "page_id": page_id,
                    "title": "",
                    "url": url,
                    "body_text": "",
                    "fetch_error": "forbidden",
                }
            if resp.status_code >= 300:
                logger.warning(
                    "confluence.fetch_failed",
                    page_id=page_id,
                    status=resp.status_code,
                )
                return None
            data = resp.json()
            title = data.get("title") or ""
            body_text = _storage_to_text(data.get("body"))
            version = (data.get("version") or {}).get("number")
            return {
                "page_id": page_id,
                "title": title,
                "url": url,
                "body_text": body_text,
                "version": version,
            }
        except Exception as exc:
            logger.warning("confluence.fetch_error", page_id=page_id, error=str(exc))
            return None
