from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlparse, urlunparse
from uuid import UUID

import httpx

from app.core.exceptions import ValidationError
from app.core.logging import get_logger
from app.core.token_crypto import decrypt_secret, encrypt_secret
from app.db.models.oauth_connection import OAuthConnection
from app.repositories.oauth_connection_repository import OAuthConnectionRepository
from app.work.adapters.splunk.normalizer import DEFAULT_FIELD_MAP

logger = get_logger(__name__)

PROVIDER = "splunk"
_SEARCH_TIMEOUT_SEC = 10.0
_ADMIN_TIMEOUT_SEC = 10.0
# Live EventResolver still requests ≤40; sync digests pull a denser sample.
_MAX_SEARCH_SIZE = 100
SYNC_SAMPLE_SIZE = 100
SYNC_EARLIEST = "-7d"
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


def _running_in_docker() -> bool:
    if os.environ.get("PRISM_IN_DOCKER", "").lower() in {"1", "true", "yes"}:
        return True
    return Path("/.dockerenv").exists()


def _http_error_message(action: str, resp: httpx.Response) -> str:
    status = resp.status_code
    body = (resp.text or "").strip().replace("\n", " ")[:180]
    if status in {401, 403}:
        return (
            f"Splunk {action} rejected credentials (HTTP {status}). "
            "Use a Splunk auth token (Authorization: Splunk <token>) or user:password."
        )
    if status >= 500:
        return f"Splunk {action} failed (HTTP {status}). The instance may be unhealthy."
    detail = f" Response: {body}" if body else ""
    return f"Splunk {action} failed (HTTP {status}).{detail}"


def _connect_error_message(url: str, exc: Exception) -> str:
    host = urlparse(url).hostname or ""
    base = f"Failed to reach Splunk at {url}: {exc}"
    if host in _LOCAL_HOSTS and _running_in_docker():
        return (
            f"{base}. Prism API runs in Docker — 'localhost' is the container, not your machine. "
            "Use https://host.docker.internal:8089 (or your host LAN IP)."
        )
    if host in _LOCAL_HOSTS:
        return (
            f"{base}. Confirm Splunk management port is reachable "
            f"(try: curl -k {url}/services/server/info)."
        )
    return (
        f"{base}. If Prism runs in Docker and Splunk is on the host, use "
        "https://host.docker.internal:8089 instead of localhost."
    )


def to_splunk_earliest(gte: str) -> str:
    """Map ES-style gte (now-7d, now-1h, now-15m, now-1d/d) to Splunk earliest."""
    raw = (gte or "now-24h").strip()
    if raw in {"now-1h", "now-60m"}:
        return "-1h"
    if raw.startswith("now-") and raw.endswith("m") and raw[4:-1].isdigit():
        return f"-{raw[4:]}"
    if raw.startswith("now-") and raw.endswith("h") and raw[4:-1].isdigit():
        return f"-{raw[4:]}"
    if raw in {"now-1d/d", "now-1d"}:
        return "-1d@d"
    if (
        raw.startswith("now-")
        and raw.endswith("d")
        and "/d" not in raw
        and raw[4:-1].isdigit()
    ):
        return f"-{raw[4:]}"
    return "-24h"


class SplunkService:
    provider = PROVIDER

    def __init__(self, oauth_repo: OAuthConnectionRepository) -> None:
        self._oauth = oauth_repo

    def is_configured(self) -> bool:
        return True

    async def get_connection(self, user_id: UUID) -> OAuthConnection | None:
        return await self._oauth.get_by_provider(user_id, PROVIDER)

    async def disconnect(self, user_id: UUID) -> None:
        await self._oauth.deactivate(user_id, PROVIDER)

    def rewrite_url_for_runtime(self, url: str) -> str:
        raw = self.validate_url(url)
        parsed = urlparse(raw)
        host = (parsed.hostname or "").lower()
        port = parsed.port
        if _running_in_docker():
            if host not in _LOCAL_HOSTS:
                return raw
            netloc = f"host.docker.internal:{port}" if port else "host.docker.internal"
            rewritten = urlunparse(parsed._replace(netloc=netloc))
            logger.info("splunk.url_rewritten_for_docker", from_url=raw, to_url=rewritten)
            return rewritten
        if host == "host.docker.internal":
            netloc = f"localhost:{port}" if port else "localhost"
            return urlunparse(parsed._replace(netloc=netloc))
        return raw

    def validate_url(self, url: str) -> str:
        raw = (url or "").strip().rstrip("/")
        parsed = urlparse(raw)
        if parsed.scheme not in {"http", "https"}:
            raise ValidationError("Splunk URL must use http or https")
        if not parsed.netloc:
            raise ValidationError("Splunk URL is missing a host")
        return raw

    def instance_identity(self, url: str) -> str:
        parsed = urlparse(self.validate_url(url))
        return parsed.netloc[:128]

    def _encode_credentials(self, *, url: str, token: str, verify_tls: bool) -> str:
        payload = {"url": url, "token": token, "verify_tls": bool(verify_tls)}
        return encrypt_secret(json.dumps(payload))

    def _decode_credentials(self, conn: OAuthConnection) -> dict[str, Any]:
        raw = decrypt_secret(conn.access_token_enc)
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValidationError("Stored Splunk credentials are invalid") from exc
        if not isinstance(data, dict) or not data.get("url"):
            raise ValidationError("Stored Splunk credentials are incomplete")
        data.setdefault("token", "")
        return data

    def _normalize_token(self, token: str) -> str:
        key = (token or "").strip().strip('"').strip("'")
        lower = key.lower()
        if lower.startswith("authorization:"):
            key = key.split(":", 1)[1].strip()
            lower = key.lower()
        if lower.startswith("splunk "):
            return key.split(" ", 1)[1].strip()
        if lower.startswith("bearer "):
            return key.split(" ", 1)[1].strip()
        return key

    def _auth_headers(self, token: str) -> dict[str, str]:
        headers = {"Accept": "application/json"}
        key = self._normalize_token(token)
        if not key or key.lower() in {"none", "n/a", "-"}:
            return headers
        # user:password → Basic for session-less ping; prefer Splunk token form.
        if ":" in key and " " not in key and len(key) < 120 and not key.startswith("ey"):
            import base64

            encoded = base64.b64encode(key.encode("utf-8")).decode("ascii")
            headers["Authorization"] = f"Basic {encoded}"
            return headers
        headers["Authorization"] = f"Splunk {key}"
        return headers

    async def ping(
        self,
        *,
        url: str,
        token: str,
        verify_tls: bool = True,
    ) -> dict[str, Any]:
        base = self.rewrite_url_for_runtime(url)
        key = self._normalize_token(token)
        if not key:
            raise ValidationError("Splunk token (or user:password) is required")
        try:
            async with httpx.AsyncClient(timeout=_ADMIN_TIMEOUT_SEC, verify=verify_tls) as client:
                resp = await client.get(
                    f"{base}/services/server/info",
                    params={"output_mode": "json"},
                    headers=self._auth_headers(key),
                )
                if resp.status_code >= 300:
                    logger.warning("splunk.ping_failed", status=resp.status_code, url=base)
                    raise ValidationError(_http_error_message("ping", resp))
                data = resp.json() if resp.content else {}
                entry = ((data.get("entry") or [{}])[0]) if isinstance(data, dict) else {}
                content = entry.get("content") if isinstance(entry, dict) else {}
                if not isinstance(content, dict):
                    content = {}
                server_name = (
                    content.get("serverName")
                    or content.get("host")
                    or self.instance_identity(base)
                )
                version = content.get("version") or content.get("build")
                return {
                    "server_name": str(server_name),
                    "version": str(version) if version else None,
                    "url": base,
                }
        except ValidationError:
            raise
        except httpx.HTTPError as exc:
            logger.warning("splunk.ping_network_error", error=str(exc), url=base)
            raise ValidationError(_connect_error_message(base, exc)) from exc

    async def connect(
        self,
        *,
        user_id: UUID,
        url: str,
        token: str,
        verify_tls: bool = True,
    ) -> OAuthConnection:
        key = self._normalize_token(token)
        # Persist the user-entered URL; rewrite only at request time for Docker.
        store_url = self.validate_url(url)
        info = await self.ping(url=store_url, token=key, verify_tls=verify_tls)
        connection = OAuthConnection(
            user_id=user_id,
            provider=PROVIDER,
            access_token_enc=self._encode_credentials(
                url=store_url, token=key, verify_tls=verify_tls
            ),
            refresh_token_enc=None,
            scopes=None,
            external_login=str(info.get("server_name") or self.instance_identity(store_url))[:255],
            external_user_id=None,
            provider_account_id=self.instance_identity(store_url),
        )
        saved = await self._oauth.upsert_connection(connection)
        logger.info(
            "splunk.connected",
            user_id=str(user_id),
            server=saved.external_login,
            url=store_url,
        )
        return saved

    async def list_indexes(self, user_id: UUID) -> list[dict[str, Any]]:
        creds = await self._require_creds(user_id)
        base = self.rewrite_url_for_runtime(str(creds["url"]))
        try:
            async with httpx.AsyncClient(
                timeout=_ADMIN_TIMEOUT_SEC, verify=bool(creds.get("verify_tls", True))
            ) as client:
                resp = await client.get(
                    f"{base}/services/data/indexes",
                    params={"output_mode": "json", "count": 0},
                    headers=self._auth_headers(str(creds.get("token") or "")),
                )
                if resp.status_code >= 300:
                    logger.warning("splunk.indexes_failed", status=resp.status_code)
                    raise ValidationError(_http_error_message("list indexes", resp))
                data = resp.json()
        except ValidationError:
            raise
        except httpx.HTTPError as exc:
            logger.warning("splunk.indexes_network_error", error=str(exc))
            raise ValidationError(_connect_error_message(base, exc)) from exc

        entries = data.get("entry") if isinstance(data, dict) else None
        if not isinstance(entries, list):
            return []
        out: list[dict[str, Any]] = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            name = str(entry.get("name") or "")
            if not name or name.startswith("_"):
                continue
            content = entry.get("content") if isinstance(entry.get("content"), dict) else {}
            try:
                docs = int(float(content.get("totalEventCount") or 0))
            except (TypeError, ValueError):
                docs = 0
            out.append(
                {
                    "name": name,
                    "docs": docs,
                    "datatype": content.get("datatype"),
                    "timestamp_field": DEFAULT_FIELD_MAP["timestamp_field"],
                }
            )
        out.sort(key=lambda r: r["name"])
        return out

    async def search(
        self,
        user_id: UUID,
        *,
        index: str,
        terms: str,
        earliest: str = "-24h",
        latest: str = "now",
        sourcetype: str | None = None,
        field_filters: dict[str, str] | None = None,
        size: int = _MAX_SEARCH_SIZE,
    ) -> list[dict[str, Any]]:
        creds = await self._require_creds(user_id)
        idx = (index or "").strip()
        if not idx:
            raise ValidationError("Splunk index is required")
        capped = max(1, min(int(size), _MAX_SEARCH_SIZE))
        # Escape quotes in user terms for SPL safety (terms already OR-joined tokens).
        safe_terms = re.sub(r'[|"\\]', " ", terms or "").strip() or "*"
        parts = [f"search index=\"{idx}\""]
        if sourcetype:
            st = re.sub(r'["\\]', "", sourcetype)[:120]
            parts.append(f"sourcetype=\"{st}\"")
        for key, value in (field_filters or {}).items():
            k = re.sub(r'[^A-Za-z0-9_./-]', "", str(key))[:80]
            v = re.sub(r'["\\]', "", str(value))[:160]
            if k and v:
                parts.append(f"{k}=\"{v}\"")
        parts.append(f"({safe_terms})")
        safe_latest = re.sub(r'[^A-Za-z0-9:@_+-]', "", latest or "now")[:32] or "now"
        parts.append(f"earliest={earliest} latest={safe_latest}")
        parts.append(f"| head {capped}")
        spl = " ".join(parts)
        base = self.rewrite_url_for_runtime(str(creds["url"]))
        try:
            async with httpx.AsyncClient(
                timeout=_SEARCH_TIMEOUT_SEC, verify=bool(creds.get("verify_tls", True))
            ) as client:
                resp = await client.post(
                    f"{base}/services/search/jobs/oneshot",
                    headers=self._auth_headers(str(creds.get("token") or "")),
                    data={
                        "search": spl,
                        "output_mode": "json",
                        "exec_mode": "oneshot",
                        "count": str(capped),
                    },
                )
                if resp.status_code >= 300:
                    logger.warning(
                        "splunk.search_failed",
                        status=resp.status_code,
                        index=idx,
                    )
                    raise ValidationError(_http_error_message("search", resp))
                data = resp.json()
        except ValidationError:
            raise
        except httpx.HTTPError as exc:
            logger.warning("splunk.search_network_error", error=str(exc))
            raise ValidationError(_connect_error_message(base, exc)) from exc

        # Oneshot JSON: { "results": [ {...}, ... ] } or results nested under results.results
        rows: list[Any] = []
        if isinstance(data, dict):
            if isinstance(data.get("results"), list):
                rows = data["results"]
            elif isinstance(data.get("results"), dict) and isinstance(
                data["results"].get("results"), list
            ):
                rows = data["results"]["results"]
        return [r for r in rows if isinstance(r, dict)]

    async def fetch_error_sample(
        self,
        user_id: UUID,
        *,
        index: str,
        sourcetype: str | None = None,
        size: int = SYNC_SAMPLE_SIZE,
        earliest: str = SYNC_EARLIEST,
    ) -> list[dict[str, Any]]:
        # Match ES sync sampling: errors + soft failures (warn / 404 / not found).
        return await self.search(
            user_id,
            index=index,
            terms=(
                "error OR exception OR traceback OR fail* OR warn* OR warning "
                'OR 404 OR "not found"'
            ),
            earliest=earliest or SYNC_EARLIEST,
            sourcetype=sourcetype,
            size=size,
        )

    async def list_saved_searches(self, user_id: UUID) -> list[dict[str, Any]]:
        creds = await self._require_creds(user_id)
        base = self.rewrite_url_for_runtime(str(creds["url"]))
        try:
            async with httpx.AsyncClient(
                timeout=_ADMIN_TIMEOUT_SEC, verify=bool(creds.get("verify_tls", True))
            ) as client:
                resp = await client.get(
                    f"{base}/services/saved/searches",
                    params={"output_mode": "json", "count": 40},
                    headers=self._auth_headers(str(creds.get("token") or "")),
                )
                if resp.status_code >= 300:
                    logger.warning("splunk.saved_searches_failed", status=resp.status_code)
                    return []
                data = resp.json()
        except httpx.HTTPError as exc:
            logger.warning("splunk.saved_searches_network_error", error=str(exc))
            return []
        entries = data.get("entry") if isinstance(data, dict) else None
        if not isinstance(entries, list):
            return []
        out: list[dict[str, Any]] = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            name = str(entry.get("name") or "")
            content = entry.get("content") if isinstance(entry.get("content"), dict) else {}
            search = str(content.get("search") or "")
            if not name or not search:
                continue
            out.append(
                {
                    "id": name,
                    "name": name,
                    "title": name,
                    "search": search[:4000],
                    "description": content.get("description"),
                    "owner": content.get("eai:acl.owner") or (entry.get("author")),
                    "is_scheduled": bool(content.get("is_scheduled")),
                    "alert_type": content.get("alert_type"),
                    "external_url": f"{base}/app/search/search?s={name}",
                }
            )
        return out

    async def list_sourcetypes(self, user_id: UUID, *, index: str | None = None) -> list[str]:
        _ = index
        creds = await self._require_creds(user_id)
        base = self.rewrite_url_for_runtime(str(creds["url"]))
        try:
            async with httpx.AsyncClient(
                timeout=_ADMIN_TIMEOUT_SEC, verify=bool(creds.get("verify_tls", True))
            ) as client:
                resp = await client.get(
                    f"{base}/services/saved/sourcetypes",
                    params={"output_mode": "json", "count": 50},
                    headers=self._auth_headers(str(creds.get("token") or "")),
                )
                if resp.status_code >= 300:
                    # Fallback path name varies by Splunk version.
                    resp = await client.get(
                        f"{base}/services/data/sourcetypes",
                        params={"output_mode": "json", "count": 50},
                        headers=self._auth_headers(str(creds.get("token") or "")),
                    )
                if resp.status_code >= 300:
                    return []
                data = resp.json()
        except httpx.HTTPError:
            return []
        entries = data.get("entry") if isinstance(data, dict) else None
        if not isinstance(entries, list):
            return []
        names = [str(e.get("name")) for e in entries if isinstance(e, dict) and e.get("name")]
        return names[:50]

    async def list_index_fields(
        self, user_id: UUID, *, index: str, limit: int = 80
    ) -> list[str]:
        """Sample field names via a bounded metadata search."""
        rows = await self.search(
            user_id,
            index=index,
            terms="*",
            earliest="-15m",
            size=min(5, limit),
        )
        keys: list[str] = []
        seen: set[str] = set()
        for row in rows:
            for key in row.keys():
                if key.startswith("_") and key not in {"_raw", "_time"}:
                    continue
                if key not in seen:
                    seen.add(key)
                    keys.append(key)
        keys.sort()
        return keys[: max(1, limit)]

    async def _require_creds(self, user_id: UUID) -> dict[str, Any]:
        conn = await self.get_connection(user_id)
        if conn is None or not conn.is_active:
            raise ValidationError("Splunk is not connected")
        return self._decode_credentials(conn)
