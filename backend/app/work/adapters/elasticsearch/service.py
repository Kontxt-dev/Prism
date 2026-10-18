from __future__ import annotations

import base64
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
from app.work.adapters.elasticsearch.normalizer import DEFAULT_FIELD_MAP

logger = get_logger(__name__)

PROVIDER = "elasticsearch"
# Align with Splunk; cold local clusters often exceed 5s on first search.
_SEARCH_TIMEOUT_SEC = 10.0
_ADMIN_TIMEOUT_SEC = 10.0
# Live EventResolver still requests ≤40; sync digests pull a denser sample.
_MAX_SEARCH_SIZE = 100
SYNC_SAMPLE_SIZE = 100
SYNC_LOOKBACK = "now-7d"
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


def _running_in_docker() -> bool:
    if os.environ.get("PRISM_IN_DOCKER", "").lower() in {"1", "true", "yes"}:
        return True
    return Path("/.dockerenv").exists()


def _exc_detail(exc: BaseException) -> str:
    """httpx timeouts often have empty str(exc); always include the type name."""
    name = type(exc).__name__
    msg = str(exc).strip()
    return f"{name}: {msg}" if msg else name


def _http_error_message(action: str, resp: httpx.Response) -> str:
    status = resp.status_code
    body = (resp.text or "").strip().replace("\n", " ")[:180]
    if status in {401, 403}:
        hint = (
            " Check the API key, or for local ES use basic auth as "
            "'basic:username:password' (e.g. basic:elastic:changeme)."
        )
        return f"Elasticsearch {action} rejected credentials (HTTP {status}).{hint}"
    if status >= 500:
        return f"Elasticsearch {action} failed (HTTP {status}). The cluster may be unhealthy."
    detail = f" Response: {body}" if body else ""
    return f"Elasticsearch {action} failed (HTTP {status}).{detail}"


def _connect_error_message(url: str, exc: Exception) -> str:
    host = urlparse(url).hostname or ""
    detail = _exc_detail(exc)
    base = f"Failed to reach Elasticsearch at {url}: {detail}"
    if isinstance(exc, (httpx.ConnectTimeout, httpx.ReadTimeout, httpx.WriteTimeout, httpx.PoolTimeout)):
        base = f"{base} (timeout after {_SEARCH_TIMEOUT_SEC:.0f}s)"
    if host in _LOCAL_HOSTS and _running_in_docker():
        return (
            f"{base}. Prism API runs in Docker — 'localhost' is the container, not your machine. "
            "Use http://host.docker.internal:9200 (or your host LAN IP)."
        )
    if host in _LOCAL_HOSTS:
        return (
            f"{base}. Confirm Elasticsearch is running and listening on that port "
            f"(try: curl {url}/)."
        )
    return (
        f"{base}. If Prism runs in Docker and ES is on the host, use "
        "http://host.docker.internal:9200 instead of localhost."
    )


class ElasticsearchService:
    provider = PROVIDER

    def __init__(self, oauth_repo: OAuthConnectionRepository) -> None:
        self._oauth = oauth_repo

    def is_configured(self) -> bool:
        # API-key connect; no server-side OAuth app required.
        return True

    async def get_connection(self, user_id: UUID) -> OAuthConnection | None:
        return await self._oauth.get_by_provider(user_id, PROVIDER)

    async def disconnect(self, user_id: UUID) -> None:
        await self._oauth.deactivate(user_id, PROVIDER)

    def rewrite_url_for_runtime(self, url: str) -> str:
        """Map localhost ↔ host.docker.internal based on where the API runs."""
        raw = self.validate_url(url)
        parsed = urlparse(raw)
        host = (parsed.hostname or "").lower()
        port = parsed.port
        if _running_in_docker():
            if host not in _LOCAL_HOSTS:
                return raw
            # Preserve port; drop userinfo (credentials belong in the API key field).
            netloc = f"host.docker.internal:{port}" if port else "host.docker.internal"
            rewritten = urlunparse(parsed._replace(netloc=netloc))
            logger.info(
                "elasticsearch.url_rewritten_for_docker",
                from_url=raw,
                to_url=rewritten,
            )
            return rewritten
        # Outside Docker: reverse previously persisted docker-internal URLs.
        if host == "host.docker.internal":
            netloc = f"localhost:{port}" if port else "localhost"
            return urlunparse(parsed._replace(netloc=netloc))
        return raw

    def validate_url(self, url: str) -> str:
        raw = (url or "").strip().rstrip("/")
        parsed = urlparse(raw)
        if parsed.scheme not in {"http", "https"}:
            raise ValidationError("Elasticsearch URL must use http or https")
        if not parsed.netloc:
            raise ValidationError("Elasticsearch URL is missing a host")
        return raw

    def cluster_identity(self, url: str) -> str:
        parsed = urlparse(self.validate_url(url))
        return parsed.netloc[:128]

    def _encode_credentials(self, *, url: str, api_key: str, verify_tls: bool) -> str:
        payload = {"url": url, "api_key": api_key, "verify_tls": bool(verify_tls)}
        return encrypt_secret(json.dumps(payload))

    def _decode_credentials(self, conn: OAuthConnection) -> dict[str, Any]:
        raw = decrypt_secret(conn.access_token_enc)
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValidationError("Stored Elasticsearch credentials are invalid") from exc
        if not isinstance(data, dict) or not data.get("url"):
            raise ValidationError("Stored Elasticsearch credentials are incomplete")
        # api_key may be empty for open local clusters.
        data.setdefault("api_key", "")
        return data

    def _auth_headers(self, api_key: str, *, mode: str | None = None) -> dict[str, str]:
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        key = self._normalize_api_key_input(api_key)
        if not key or key.lower() in {"none", "n/a", "-"}:
            return headers
        lower = key.lower()
        if lower.startswith("apikey "):
            token = key.split(" ", 1)[1].strip()
            headers["Authorization"] = f"ApiKey {token}"
            return headers
        if lower.startswith("basic "):
            headers["Authorization"] = f"Basic {key.split(' ', 1)[1].strip()}"
            return headers
        # basic:user:password for local Elasticsearch security
        if lower.startswith("basic:"):
            user_pass = key.split(":", 1)[1]
            encoded = base64.b64encode(user_pass.encode("utf-8")).decode("ascii")
            headers["Authorization"] = f"Basic {encoded}"
            return headers

        use_basic = mode == "basic" or self._looks_like_basic_user_pass(key)
        if use_basic:
            encoded = base64.b64encode(key.encode("utf-8")).decode("ascii")
            headers["Authorization"] = f"Basic {encoded}"
            return headers
        headers["Authorization"] = f"ApiKey {key}"
        return headers

    @staticmethod
    def _normalize_api_key_input(api_key: str) -> str:
        """Accept raw keys or values pasted from curl Authorization headers."""
        key = (api_key or "").strip().strip('"').strip("'")
        lower = key.lower()
        if lower.startswith("authorization:"):
            key = key.split(":", 1)[1].strip()
            lower = key.lower()
        # Collapse accidental "ApiKey ApiKey <token>"
        if lower.startswith("apikey "):
            rest = key.split(" ", 1)[1].strip()
            if rest.lower().startswith("apikey "):
                rest = rest.split(" ", 1)[1].strip()
            return f"ApiKey {rest}"
        return key

    @staticmethod
    def _looks_like_basic_user_pass(key: str) -> bool:
        """Treat elastic:password (and similar) as HTTP Basic, not ApiKey."""
        if ":" not in key or key.count(" ") > 0:
            return False
        user, _, password = key.partition(":")
        if not user or not password:
            return False
        # Encoded Elastic API keys are long base64; never treat those as user:pass
        # even if a ':' appears (rare) — prefer length/alphabet checks.
        if len(user) > 40 or len(key) > 80:
            return False
        if re.fullmatch(r"[A-Za-z0-9+/=_-]+", key) and key.endswith("="):
            return False
        known = {
            "elastic",
            "admin",
            "kibana",
            "kibana_system",
            "logstash_system",
            "beats_system",
            "apm_system",
            "remote_monitoring_user",
            "user",
        }
        if user.lower() in known:
            return True
        # Short alphabetic usernames are almost never Elastic API key ids.
        return bool(re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{0,31}", user)) and len(password) <= 256

    async def ping(
        self,
        *,
        url: str,
        api_key: str,
        verify_tls: bool = True,
    ) -> dict[str, Any]:
        base = self.rewrite_url_for_runtime(url)
        key = (api_key or "").strip()
        try:
            async with httpx.AsyncClient(timeout=_ADMIN_TIMEOUT_SEC, verify=verify_tls) as client:
                resp = await client.get(f"{base}/", headers=self._auth_headers(key))
                # If ApiKey was wrong but credential looks like user:pass, retry Basic.
                if (
                    resp.status_code in {401, 403}
                    and key
                    and ":" in key
                    and not key.lower().startswith(("basic:", "basic ", "apikey "))
                    and not self._looks_like_basic_user_pass(key)
                ):
                    retry = await client.get(
                        f"{base}/", headers=self._auth_headers(key, mode="basic")
                    )
                    if retry.status_code < 300:
                        resp = retry
                if resp.status_code >= 300:
                    logger.warning(
                        "elasticsearch.ping_failed",
                        status=resp.status_code,
                        url=base,
                    )
                    raise ValidationError(_http_error_message("ping", resp))
                data = resp.json() if resp.content else {}
                return {
                    "cluster_name": data.get("cluster_name") or self.cluster_identity(base),
                    "version": (data.get("version") or {}).get("number"),
                    "tagline": data.get("tagline"),
                    "url": base,
                }
        except ValidationError:
            raise
        except httpx.HTTPError as exc:
            logger.warning(
                "elasticsearch.ping_network_error",
                error=_exc_detail(exc),
                error_type=type(exc).__name__,
                url=base,
            )
            raise ValidationError(_connect_error_message(base, exc)) from exc

    async def connect(
        self,
        *,
        user_id: UUID,
        url: str,
        api_key: str,
        verify_tls: bool = True,
    ) -> OAuthConnection:
        # Empty key allowed for open clusters; non-empty recommended for secured ES.
        key = (api_key or "").strip()
        # Persist the user-entered URL; rewrite only at request time for Docker.
        store_url = self.validate_url(url)
        info = await self.ping(url=store_url, api_key=key, verify_tls=verify_tls)
        connection = OAuthConnection(
            user_id=user_id,
            provider=PROVIDER,
            access_token_enc=self._encode_credentials(
                url=store_url, api_key=key, verify_tls=verify_tls
            ),
            refresh_token_enc=None,
            scopes=None,
            external_login=str(info.get("cluster_name") or self.cluster_identity(store_url))[:255],
            external_user_id=None,
            provider_account_id=self.cluster_identity(store_url),
        )
        saved = await self._oauth.upsert_connection(connection)
        logger.info(
            "elasticsearch.connected",
            user_id=str(user_id),
            cluster=saved.external_login,
            url=store_url,
        )
        return saved

    async def list_indices(self, user_id: UUID) -> list[dict[str, Any]]:
        creds = await self._require_creds(user_id)
        base = self.rewrite_url_for_runtime(str(creds["url"]))
        try:
            async with httpx.AsyncClient(
                timeout=_ADMIN_TIMEOUT_SEC, verify=bool(creds.get("verify_tls", True))
            ) as client:
                resp = await client.get(
                    f"{base}/_cat/indices",
                    params={"format": "json", "h": "index,docs.count,store.size,health"},
                    headers=self._auth_headers(str(creds.get("api_key") or "")),
                )
                if resp.status_code >= 300:
                    logger.warning("elasticsearch.indices_failed", status=resp.status_code)
                    raise ValidationError(_http_error_message("list indices", resp))
                rows = resp.json()
        except ValidationError:
            raise
        except httpx.HTTPError as exc:
            logger.warning(
                "elasticsearch.indices_network_error",
                error=_exc_detail(exc),
                error_type=type(exc).__name__,
            )
            raise ValidationError(_connect_error_message(base, exc)) from exc
        if not isinstance(rows, list):
            return []
        out: list[dict[str, Any]] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            name = str(row.get("index") or "")
            if not name or name.startswith("."):
                continue
            docs_raw = row.get("docs.count") or row.get("docs.count") or "0"
            try:
                docs = int(str(docs_raw).replace(",", "") or "0")
            except ValueError:
                docs = 0
            out.append(
                {
                    "name": name,
                    "docs": docs,
                    "store_size": row.get("store.size"),
                    "health": row.get("health"),
                    "timestamp_field": DEFAULT_FIELD_MAP["timestamp_field"],
                }
            )
        out.sort(key=lambda r: r["name"])
        return out

    async def search_raw(
        self,
        user_id: UUID,
        *,
        index_pattern: str,
        query_dsl: dict[str, Any],
        size: int = _MAX_SEARCH_SIZE,
    ) -> dict[str, Any]:
        """POST _search and return the full JSON body (hits + aggregations)."""
        creds = await self._require_creds(user_id)
        pattern = (index_pattern or "").strip()
        if not pattern:
            raise ValidationError("Index pattern is required")
        capped = max(1, min(int(size), _MAX_SEARCH_SIZE))
        body = dict(query_dsl)
        body["size"] = capped
        base = self.rewrite_url_for_runtime(str(creds["url"]))
        try:
            async with httpx.AsyncClient(
                timeout=_SEARCH_TIMEOUT_SEC, verify=bool(creds.get("verify_tls", True))
            ) as client:
                resp = await client.post(
                    f"{base}/{pattern}/_search",
                    headers=self._auth_headers(str(creds.get("api_key") or "")),
                    json=body,
                )
                if resp.status_code >= 300:
                    logger.warning(
                        "elasticsearch.search_failed",
                        status=resp.status_code,
                        index=pattern,
                    )
                    raise ValidationError(_http_error_message("search", resp))
                data = resp.json()
        except ValidationError:
            raise
        except httpx.HTTPError as exc:
            logger.warning(
                "elasticsearch.search_network_error",
                error=_exc_detail(exc),
                error_type=type(exc).__name__,
                index=pattern,
                timeout_sec=_SEARCH_TIMEOUT_SEC,
            )
            raise ValidationError(_connect_error_message(base, exc)) from exc
        return data if isinstance(data, dict) else {}

    async def search(
        self,
        user_id: UUID,
        *,
        index_pattern: str,
        query_dsl: dict[str, Any],
        size: int = _MAX_SEARCH_SIZE,
    ) -> list[dict[str, Any]]:
        data = await self.search_raw(
            user_id,
            index_pattern=index_pattern,
            query_dsl=query_dsl,
            size=size,
        )
        hits = ((data.get("hits") or {}).get("hits")) or []
        return [h for h in hits if isinstance(h, dict)]

    async def fetch_error_sample(
        self,
        user_id: UUID,
        *,
        index_pattern: str,
        field_map: dict[str, Any] | None = None,
        size: int = SYNC_SAMPLE_SIZE,
        lookback: str = SYNC_LOOKBACK,
    ) -> list[dict[str, Any]]:
        fmap = {**DEFAULT_FIELD_MAP, **(field_map or {})}
        ts_field = fmap.get("timestamp_field") or "@timestamp"
        level_field = fmap.get("level_field") or "log.level"
        message_field = fmap.get("message_field") or "message"
        stack_field = fmap.get("stack_field") or "error.stack_trace"
        service_field = fmap.get("service_field") or "service.name"
        exception_field = fmap.get("exception_field") or "error.type"
        gte = (lookback or SYNC_LOOKBACK).strip() or SYNC_LOOKBACK
        level_fields = []
        for f in (level_field, "log.level", "level", "severity"):
            if f and f not in level_fields:
                level_fields.append(f)
        error_levels = ["error", "fatal", "critical", "ERROR", "FATAL", "CRITICAL"]
        # Also sample WARNING soft-failures (404 / not found) — common outside ECS.
        warn_levels = ["warning", "warn", "WARNING", "WARN"]
        should: list[dict[str, Any]] = []
        for f in level_fields:
            should.append({"terms": {f: error_levels + warn_levels}})
        should.append(
            {
                "query_string": {
                    "query": (
                        "exception OR error OR panic OR traceback OR fail* "
                        'OR warn* OR 404 OR "not found"'
                    ),
                    "fields": [message_field],
                    "default_operator": "OR",
                    "lenient": True,
                }
            }
        )
        dsl = {
            # Prefer _doc over _id as tiebreaker — _id is not fielddata-enabled
            # on modern Elasticsearch and returns 400 (Fielddata is disabled on [_id]).
            "sort": [{ts_field: "desc"}, {"_doc": "asc"}],
            "query": {
                "bool": {
                    "filter": [
                        {"range": {ts_field: {"gte": gte, "lte": "now"}}},
                    ],
                    "should": should,
                    "minimum_should_match": 1,
                }
            },
            "_source": [
                ts_field,
                message_field,
                level_field,
                "level",
                "log.level",
                service_field,
                stack_field,
                exception_field,
                "trace.id",
            ],
        }
        return await self.search(user_id, index_pattern=index_pattern, query_dsl=dsl, size=size)

    async def list_index_fields(
        self, user_id: UUID, *, index_pattern: str, limit: int = 80
    ) -> list[str]:
        """Return field names from index mappings (catalog foundation)."""
        meta = await self.list_index_field_meta(
            user_id, index_pattern=index_pattern, limit=limit
        )
        return [str(m["name"]) for m in meta if m.get("name")]

    async def list_index_field_meta(
        self, user_id: UUID, *, index_pattern: str, limit: int = 120
    ) -> list[dict[str, Any]]:
        """Return field metadata including ES type + aggregatable hint."""
        creds = await self._require_creds(user_id)
        base = self.rewrite_url_for_runtime(str(creds["url"]))
        pattern = (index_pattern or "").strip() or "*"
        try:
            async with httpx.AsyncClient(
                timeout=_ADMIN_TIMEOUT_SEC, verify=bool(creds.get("verify_tls", True))
            ) as client:
                resp = await client.get(
                    f"{base}/{pattern}/_mapping",
                    headers=self._auth_headers(str(creds.get("api_key") or "")),
                )
                if resp.status_code >= 300:
                    logger.warning("elasticsearch.mapping_failed", status=resp.status_code)
                    return []
                data = resp.json() if resp.content else {}
        except httpx.HTTPError as exc:
            logger.warning("elasticsearch.mapping_network_error", error=str(exc))
            return []
        fields: list[dict[str, Any]] = []
        seen: set[str] = set()

        def _walk(props: dict[str, Any], prefix: str = "") -> None:
            for name, body in props.items():
                if not isinstance(body, dict):
                    continue
                path = f"{prefix}.{name}" if prefix else name
                ftype = str(body.get("type") or "").lower() or (
                    "object" if isinstance(body.get("properties"), dict) else ""
                )
                # Multi-fields (text + .keyword) — mark keyword as aggregatable.
                fields_obj = body.get("fields") if isinstance(body.get("fields"), dict) else {}
                has_keyword = "keyword" in fields_obj
                aggregatable = ftype in {
                    "keyword",
                    "integer",
                    "long",
                    "short",
                    "byte",
                    "double",
                    "float",
                    "half_float",
                    "scaled_float",
                    "boolean",
                    "ip",
                    "date",
                }
                if path not in seen:
                    seen.add(path)
                    fields.append(
                        {
                            "name": path,
                            "type": ftype or "unknown",
                            "aggregatable": bool(aggregatable),
                            "has_keyword_subfield": bool(has_keyword and ftype == "text"),
                        }
                    )
                nested = body.get("properties")
                if isinstance(nested, dict):
                    _walk(nested, path)
                for sub, sub_body in fields_obj.items():
                    sub_path = f"{path}.{sub}"
                    if sub_path in seen:
                        continue
                    seen.add(sub_path)
                    sub_type = ""
                    if isinstance(sub_body, dict):
                        sub_type = str(sub_body.get("type") or "").lower()
                    fields.append(
                        {
                            "name": sub_path,
                            "type": sub_type or "keyword",
                            "aggregatable": sub_type != "text",
                            "has_keyword_subfield": False,
                        }
                    )

        if isinstance(data, dict):
            for _idx, idx_body in data.items():
                mappings = (idx_body or {}).get("mappings") if isinstance(idx_body, dict) else None
                props = (mappings or {}).get("properties") if isinstance(mappings, dict) else None
                if isinstance(props, dict):
                    _walk(props)
        fields.sort(key=lambda m: str(m.get("name") or ""))
        return fields[: max(1, limit)]

    async def list_kibana_saved_searches(self, user_id: UUID) -> list[dict[str, Any]]:
        """Best-effort Kibana saved searches via Find API (needs kibana reachable)."""
        _ = user_id
        # Kibana URL lives on bindings; connector-level fetch is best-effort empty
        # unless a future dedicated Kibana credential exists. Catalog still stores
        # ES field/index metadata; saved searches arrive when binding sync passes
        # kibana_url into a dedicated helper.
        return []

    async def list_kibana_saved_searches_at(
        self, user_id: UUID, *, kibana_url: str | None
    ) -> list[dict[str, Any]]:
        if not (kibana_url or "").strip():
            return []
        creds = await self._require_creds(user_id)
        base = str(kibana_url).rstrip("/")
        # When Kibana is on host machine from Docker, rewrite like ES URL.
        if "localhost" in base or "127.0.0.1" in base:
            base = self.rewrite_url_for_runtime(base)
        try:
            async with httpx.AsyncClient(
                timeout=_ADMIN_TIMEOUT_SEC, verify=bool(creds.get("verify_tls", True))
            ) as client:
                resp = await client.get(
                    f"{base}/api/saved_objects/_find",
                    params={"type": "search", "per_page": 40},
                    headers={
                        **self._auth_headers(str(creds.get("api_key") or "")),
                        "kbn-xsrf": "true",
                    },
                )
                if resp.status_code >= 300:
                    logger.warning("kibana.saved_searches_failed", status=resp.status_code)
                    return []
                data = resp.json() if resp.content else {}
        except httpx.HTTPError as exc:
            logger.warning("kibana.saved_searches_network_error", error=str(exc))
            return []
        rows = data.get("saved_objects") if isinstance(data, dict) else None
        if not isinstance(rows, list):
            return []
        out: list[dict[str, Any]] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            attrs = row.get("attributes") if isinstance(row.get("attributes"), dict) else {}
            title = str(attrs.get("title") or row.get("id") or "saved search")
            kibana_search = attrs.get("kibanaSavedObjectMeta") or {}
            search_source = ""
            if isinstance(kibana_search, dict):
                search_source = str(kibana_search.get("searchSourceJSON") or "")[:4000]
            out.append(
                {
                    "id": str(row.get("id") or title),
                    "title": title,
                    "name": title,
                    "search": search_source,
                    "description": attrs.get("description"),
                    "external_url": f"{base}/app/discover#/view/{row.get('id')}",
                }
            )
        return out

    async def list_kibana_alert_rules(self, user_id: UUID) -> list[dict[str, Any]]:
        _ = user_id
        return []

    async def _require_creds(self, user_id: UUID) -> dict[str, Any]:
        conn = await self.get_connection(user_id)
        if conn is None or not conn.is_active:
            raise ValidationError("Elasticsearch is not connected")
        return self._decode_credentials(conn)
