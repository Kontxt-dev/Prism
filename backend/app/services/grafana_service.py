"""Grafana connector — API token for live metrics + optional webhook enablement."""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse, urlunparse
from uuid import UUID

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.enums import WorkEntityType, WorkProvider
from app.core.exceptions import ValidationError
from app.core.logging import get_logger
from app.core.token_crypto import decrypt_secret, encrypt_secret
from app.db.models.oauth_connection import OAuthConnection
from app.repositories.oauth_connection_repository import OAuthConnectionRepository
from app.repositories.work_repository import WorkEntityRepository

logger = get_logger(__name__)

PROVIDER = "grafana"
_PLACEHOLDER_TOKEN = "grafana-webhook"
_ADMIN_TIMEOUT_SEC = 10.0
_QUERY_TIMEOUT_SEC = 15.0
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}

# Soft fallbacks only — prefer names discovered from the live Prometheus catalog.
_FALLBACK_HTTP_COUNTERS = (
    "http_requests_total",
    "http_server_requests_seconds_count",
    "http_server_request_duration_seconds_count",
    "nginx_http_requests_total",
    "istio_requests_total",
)
_FALLBACK_LATENCY_BUCKETS = (
    "http_request_duration_seconds_bucket",
    "http_server_request_duration_seconds_bucket",
    "http_server_requests_seconds_bucket",
)
_FALLBACK_CPU = ("process_cpu_seconds_total", "container_cpu_usage_seconds_total")

# Route-ish / status-ish label hints; intersected with discovered label names.
_ROUTE_LABEL_HINTS = (
    "handler",
    "path",
    "route",
    "uri",
    "endpoint",
    "http_route",
    "http_target",
)
_STATUS_LABEL_HINTS = ("status", "code", "status_code", "http_status_code", "response_code")

# Placeholder resource ids that must never be used as Prometheus datasource UIDs.
_NON_DATASOURCE_IDS = frozenset({"", "alerts", "webhook", "none"})

_HTTP_PATH_RE = re.compile(r"(/(?:api/)?[A-Za-z0-9_./{}*-]+)")

# Cap exploration, not a hard product limit — stop early once we have useful series.
_MAX_PROBE_ATTEMPTS = 12
_MAX_LIVE_SERIES_KEEP = 8
# Bound what we *digest* onto the binding — enough to ground probes offline.
_VOCAB_METRIC_CAP = 80
_VOCAB_LABEL_CAP = 40
_DASHBOARD_DIGEST_CAP = 20
_DASHBOARD_DETAIL_CAP = 5  # deep-fetch this many dashboards for panel PromQL
_PANEL_QUERY_CAP = 24
_ROUTE_ASK_RE = re.compile(
    r"\b("
    r"which|highest|slowest|worst|hottest|"
    r"per[- ]?(?:route|handler|endpoint|path)|"
    r"by\s+(?:route|handler|endpoint|path)|"
    r"across\s+(?:routes|handlers|endpoints)|"
    r"each\s+(?:route|handler|endpoint)"
    r")\b",
    re.I,
)
# Dashboard inventory — require dashboard context. Bare "uid" alone matches
# Grafana API paths like /api/datasources/uid/X/health and must NOT trip this.
_DASHBOARD_INVENTORY_RE = re.compile(
    r"\b("
    r"(?:dashboard\s+)?(?:title|panels?)|"
    r"panel\s+titles?|"
    r"provision(?:ed|ing)?|"
    r"which\s+dashboard|what\s+dashboard|dashboard\s+(?:is|are|name|uid)|"
    r"dashboard\s+uid|uid\s+of\s+(?:the\s+)?dashboard|"
    r"included\s+in\s+it|what\s+panels"
    r")\b",
    re.I,
)
_DATASOURCE_HEALTH_RE = re.compile(
    r"\b("
    r"datasource\s+health|health\s+status|"
    r"datasources?/uid/|"
    r"/api/datasources|"
    r"verify\s+(?:the\s+)?(?:prometheus\s+)?datasource|"
    r"prometheus\s+datasource.*health|health.*prometheus\s+datasource"
    r")\b",
    re.I,
)
_DATASOURCE_UID_IN_PATH_RE = re.compile(
    r"/api/datasources/uid/([^/\s?'\"]+)(?:/health)?",
    re.I,
)


def _is_prometheus_ds_uid(uid: str | None) -> bool:
    return bool(uid) and str(uid).strip().lower() not in _NON_DATASOURCE_IDS


def _running_in_docker() -> bool:
    if os.environ.get("PRISM_IN_DOCKER", "").lower() in {"1", "true", "yes"}:
        return True
    return Path("/.dockerenv").exists()


def _exc_detail(exc: BaseException) -> str:
    name = type(exc).__name__
    msg = str(exc).strip()
    return f"{name}: {msg}" if msg else name


class GrafanaService:
    provider = PROVIDER

    def __init__(self, oauth_repo: OAuthConnectionRepository) -> None:
        self._oauth = oauth_repo

    def is_configured(self) -> bool:
        # API-key connect; webhook secret is optional for inbound alerts.
        return True

    def webhook_configured(self) -> bool:
        return bool((settings.grafana_webhook_secret or "").strip())

    async def get_connection(self, user_id: UUID) -> OAuthConnection | None:
        return await self._oauth.get_by_provider(user_id, PROVIDER)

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
            logger.info("grafana.url_rewritten_for_docker", from_url=raw, to_url=rewritten)
            return rewritten
        if host == "host.docker.internal":
            netloc = f"localhost:{port}" if port else "localhost"
            return urlunparse(parsed._replace(netloc=netloc))
        return raw

    def validate_url(self, url: str) -> str:
        raw = (url or "").strip().rstrip("/")
        parsed = urlparse(raw)
        if parsed.scheme not in {"http", "https"}:
            raise ValidationError("Grafana URL must use http or https")
        if not parsed.netloc:
            raise ValidationError("Grafana URL is missing a host")
        return raw

    def instance_identity(self, url: str) -> str:
        parsed = urlparse(self.validate_url(url))
        return parsed.netloc[:128]

    def _encode_credentials(
        self, *, url: str, api_token: str, verify_tls: bool, mode: str = "api"
    ) -> str:
        payload = {
            "url": url,
            "api_token": api_token,
            "verify_tls": bool(verify_tls),
            "mode": mode,
        }
        return encrypt_secret(json.dumps(payload))

    def _decode_credentials(self, conn: OAuthConnection) -> dict[str, Any]:
        raw = decrypt_secret(conn.access_token_enc)
        if raw == _PLACEHOLDER_TOKEN:
            return {"url": "", "api_token": "", "verify_tls": True, "mode": "webhook"}
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValidationError("Stored Grafana credentials are invalid") from exc
        if not isinstance(data, dict):
            raise ValidationError("Stored Grafana credentials are incomplete")
        data.setdefault("api_token", data.get("token") or "")
        data.setdefault("url", "")
        data.setdefault("verify_tls", True)
        data.setdefault("mode", "api" if data.get("url") else "webhook")
        return data

    async def _require_creds(self, user_id: UUID) -> dict[str, Any]:
        conn = await self.get_connection(user_id)
        if conn is None or not conn.is_active:
            raise ValidationError("Grafana is not connected")
        creds = self._decode_credentials(conn)
        if creds.get("mode") == "webhook" or not creds.get("url") or not creds.get("api_token"):
            raise ValidationError(
                "Grafana API is not connected. Connect with a Grafana URL and service account token."
            )
        return creds

    def _auth_headers(self, token: str) -> dict[str, str]:
        key = (token or "").strip()
        return {
            "Authorization": f"Bearer {key}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

    async def status(self, user_id: UUID) -> dict:
        active = await self._oauth.get_by_provider(user_id, PROVIDER)
        webhook_ok = self.webhook_configured()
        if active is None:
            # Webhook secret alone is not a connection — require an oauth row
            # (API token or explicit webhook_only connect).
            return {
                "provider": PROVIDER,
                "configured": True,
                "connected": False,
                "login": None,
                "scopes": None,
                "mode": None,
                "webhook_configured": webhook_ok,
                "live_query_capable": False,
            }
        try:
            creds = self._decode_credentials(active)
        except ValidationError:
            creds = {"mode": "webhook", "url": ""}
        mode = str(creds.get("mode") or "webhook")
        login = active.external_login
        if mode == "api" and creds.get("url"):
            login = login or self.instance_identity(str(creds["url"]))
        live_capable = bool(
            mode == "api" and creds.get("url") and creds.get("api_token")
        )
        return {
            "provider": PROVIDER,
            "configured": True,
            "connected": True,
            "login": login,
            "scopes": None,
            "mode": mode,
            "webhook_configured": webhook_ok,
            "instance_url": creds.get("url") or None,
            "live_query_capable": live_capable,
        }

    async def ping(
        self, *, url: str, api_token: str, verify_tls: bool = True
    ) -> dict[str, Any]:
        base = self.rewrite_url_for_runtime(url)
        token = (api_token or "").strip()
        if not token:
            raise ValidationError("Grafana service account token is required")
        try:
            async with httpx.AsyncClient(
                timeout=_ADMIN_TIMEOUT_SEC, verify=verify_tls
            ) as client:
                resp = await client.get(
                    f"{base}/api/org",
                    headers=self._auth_headers(token),
                )
                if resp.status_code >= 300:
                    raise ValidationError(
                        f"Grafana ping failed (HTTP {resp.status_code}). "
                        "Check the URL and service account token."
                    )
                org = resp.json() if resp.content else {}
                health = await client.get(f"{base}/api/health")
                version = None
                if health.status_code < 300:
                    try:
                        version = (health.json() or {}).get("version")
                    except Exception:
                        version = None
        except ValidationError:
            raise
        except httpx.HTTPError as exc:
            raise ValidationError(
                f"Failed to reach Grafana at {base}: {_exc_detail(exc)}"
            ) from exc
        return {
            "url": base,
            "org_name": (org or {}).get("name") if isinstance(org, dict) else None,
            "org_id": (org or {}).get("id") if isinstance(org, dict) else None,
            "version": version,
        }

    async def connect(
        self,
        user_id: UUID,
        *,
        url: str | None = None,
        api_token: str | None = None,
        verify_tls: bool = True,
        webhook_only: bool = False,
    ) -> OAuthConnection:
        if webhook_only or (not url and not api_token):
            if not self.webhook_configured():
                raise ValidationError(
                    "Grafana webhook is not configured. Set GRAFANA_WEBHOOK_SECRET, "
                    "or connect with a Grafana URL and service account token."
                )
            connection = OAuthConnection(
                user_id=user_id,
                provider=PROVIDER,
                access_token_enc=encrypt_secret(_PLACEHOLDER_TOKEN),
                refresh_token_enc=None,
                scopes=None,
                external_login="webhook",
                external_user_id=None,
                provider_account_id="grafana-webhook",
                connected_by_user_id=user_id,
            )
            await self._oauth.attach_organization(connection, user_id)
            return await self._oauth.upsert_connection(connection)

        token = (api_token or "").strip()
        # Persist the user-entered URL; rewrite only at request time for Docker.
        store_url = self.validate_url(str(url or ""))
        info = await self.ping(url=store_url, api_token=token, verify_tls=verify_tls)
        connection = OAuthConnection(
            user_id=user_id,
            provider=PROVIDER,
            access_token_enc=self._encode_credentials(
                url=store_url, api_token=token, verify_tls=verify_tls, mode="api"
            ),
            refresh_token_enc=None,
            scopes=None,
            external_login=str(info.get("org_name") or self.instance_identity(store_url))[:255],
            external_user_id=str(info.get("org_id") or "")[:128] or None,
            provider_account_id=self.instance_identity(store_url),
            connected_by_user_id=user_id,
        )
        await self._oauth.attach_organization(connection, user_id)
        saved = await self._oauth.upsert_connection(connection)
        logger.info(
            "grafana.connected",
            user_id=str(user_id),
            org=saved.external_login,
            url=store_url,
        )
        return saved

    async def disconnect(self, user_id: UUID) -> None:
        await self._oauth.deactivate(user_id, PROVIDER)

    async def list_datasources(self, user_id: UUID) -> list[dict[str, Any]]:
        creds = await self._require_creds(user_id)
        base = self.rewrite_url_for_runtime(str(creds["url"]))
        try:
            async with httpx.AsyncClient(
                timeout=_ADMIN_TIMEOUT_SEC, verify=bool(creds.get("verify_tls", True))
            ) as client:
                resp = await client.get(
                    f"{base}/api/datasources",
                    headers=self._auth_headers(str(creds.get("api_token") or "")),
                )
                if resp.status_code >= 300:
                    raise ValidationError(
                        f"Grafana list datasources failed (HTTP {resp.status_code})"
                    )
                rows = resp.json()
        except ValidationError:
            raise
        except httpx.HTTPError as exc:
            raise ValidationError(
                f"Failed to list Grafana datasources: {_exc_detail(exc)}"
            ) from exc
        if not isinstance(rows, list):
            return []
        out: list[dict[str, Any]] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            uid = str(row.get("uid") or "")
            name = str(row.get("name") or "")
            dtype = str(row.get("type") or "")
            if not uid and not name:
                continue
            out.append(
                {
                    "uid": uid,
                    "name": name,
                    "type": dtype,
                    "is_default": bool(row.get("isDefault")),
                    "url": row.get("url"),
                }
            )
        out.sort(key=lambda r: (0 if r.get("is_default") else 1, r.get("name") or ""))
        return out

    async def check_datasource_health(
        self,
        user_id: UUID,
        *,
        datasource_uid: str,
    ) -> dict[str, Any]:
        """GET /api/datasources/uid/{uid}/health via the connected Grafana token."""
        uid = (datasource_uid or "").strip()
        if not uid:
            raise ValidationError("datasource uid is required")
        creds = await self._require_creds(user_id)
        base = self.rewrite_url_for_runtime(str(creds["url"]))
        try:
            async with httpx.AsyncClient(
                timeout=_ADMIN_TIMEOUT_SEC, verify=bool(creds.get("verify_tls", True))
            ) as client:
                resp = await client.get(
                    f"{base}/api/datasources/uid/{uid}/health",
                    headers=self._auth_headers(str(creds.get("api_token") or "")),
                )
                body: dict[str, Any] = {}
                try:
                    raw = resp.json() if resp.content else {}
                    if isinstance(raw, dict):
                        body = raw
                except Exception:
                    body = {"raw": (resp.text or "")[:300]}
        except httpx.HTTPError as exc:
            raise ValidationError(
                f"Grafana datasource health failed: {_exc_detail(exc)}"
            ) from exc
        return {
            "uid": uid,
            "http_status": resp.status_code,
            "status": body.get("status") or ("OK" if resp.status_code < 300 else "error"),
            "message": body.get("message") or body.get("error") or "",
            "details": body.get("details"),
            "endpoint": f"/api/datasources/uid/{uid}/health",
            "ok": resp.status_code < 300
            and str(body.get("status") or "").upper() in {"", "OK", "SUCCESS"},
        }

    async def list_dashboards(self, user_id: UUID, *, limit: int = 40) -> list[dict[str, Any]]:
        creds = await self._require_creds(user_id)
        base = self.rewrite_url_for_runtime(str(creds["url"]))
        try:
            async with httpx.AsyncClient(
                timeout=_ADMIN_TIMEOUT_SEC, verify=bool(creds.get("verify_tls", True))
            ) as client:
                resp = await client.get(
                    f"{base}/api/search",
                    params={"type": "dash-db", "limit": max(1, min(limit, 100))},
                    headers=self._auth_headers(str(creds.get("api_token") or "")),
                )
                if resp.status_code >= 300:
                    raise ValidationError(
                        f"Grafana list dashboards failed (HTTP {resp.status_code})"
                    )
                rows = resp.json()
        except ValidationError:
            raise
        except httpx.HTTPError as exc:
            raise ValidationError(
                f"Failed to list Grafana dashboards: {_exc_detail(exc)}"
            ) from exc
        if not isinstance(rows, list):
            return []
        out: list[dict[str, Any]] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            uid = str(row.get("uid") or "")
            title = str(row.get("title") or "")
            if not uid:
                continue
            url_path = row.get("url") or f"/d/{uid}"
            out.append(
                {
                    "uid": uid,
                    "title": title,
                    "url": f"{base}{url_path}" if str(url_path).startswith("/") else str(url_path),
                    "folder_title": row.get("folderTitle"),
                    "tags": row.get("tags") or [],
                }
            )
        return out

    async def get_dashboard(
        self, user_id: UUID, *, uid: str
    ) -> dict[str, Any] | None:
        """Fetch one dashboard JSON by uid (for panel PromQL digest)."""
        creds = await self._require_creds(user_id)
        base = self.rewrite_url_for_runtime(str(creds["url"]))
        dash_uid = (uid or "").strip()
        if not dash_uid:
            return None
        try:
            async with httpx.AsyncClient(
                timeout=_ADMIN_TIMEOUT_SEC, verify=bool(creds.get("verify_tls", True))
            ) as client:
                resp = await client.get(
                    f"{base}/api/dashboards/uid/{dash_uid}",
                    headers=self._auth_headers(str(creds.get("api_token") or "")),
                )
                if resp.status_code >= 300:
                    return None
                data = resp.json()
        except httpx.HTTPError:
            return None
        return data if isinstance(data, dict) else None

    @staticmethod
    def extract_panel_queries(
        dashboard_payload: dict[str, Any],
        *,
        dashboard_uid: str | None = None,
        dashboard_title: str | None = None,
        limit: int = _PANEL_QUERY_CAP,
    ) -> list[dict[str, Any]]:
        """Pull Prometheus exprs from dashboard panels (title → expr). Skip non-Prom targets."""
        dash = dashboard_payload.get("dashboard")
        if not isinstance(dash, dict):
            dash = dashboard_payload
        title = dashboard_title or str(dash.get("title") or "")
        uid = dashboard_uid or str(dash.get("uid") or "")
        panels = dash.get("panels") if isinstance(dash.get("panels"), list) else []
        # Nested rows
        expanded: list[dict[str, Any]] = []
        for panel in panels:
            if not isinstance(panel, dict):
                continue
            expanded.append(panel)
            nested = panel.get("panels")
            if isinstance(nested, list):
                expanded.extend(p for p in nested if isinstance(p, dict))

        out: list[dict[str, Any]] = []
        seen: set[str] = set()
        for panel in expanded:
            panel_title = str(panel.get("title") or "").strip() or "panel"
            targets = panel.get("targets")
            if not isinstance(targets, list):
                continue
            for target in targets:
                if not isinstance(target, dict):
                    continue
                expr = str(target.get("expr") or target.get("query") or "").strip()
                if not expr:
                    continue
                # Prefer prometheus-looking targets; skip empty datasource types when expr present.
                ds = target.get("datasource")
                ds_type = ""
                if isinstance(ds, dict):
                    ds_type = str(ds.get("type") or "").lower()
                elif isinstance(ds, str):
                    ds_type = ds.lower()
                if ds_type and "prometheus" not in ds_type and ds_type not in {
                    "",
                    "prometheus",
                    "-- grafana --",
                }:
                    # Allow when type omitted; skip obvious non-prom (loki, tempo, …).
                    if ds_type in {"loki", "tempo", "elasticsearch", "cloudwatch", "mysql", "postgres"}:
                        continue
                key = f"{panel_title}::{expr}"
                if key in seen:
                    continue
                seen.add(key)
                out.append(
                    {
                        "title": panel_title,
                        "expr": expr,
                        "dashboard_uid": uid or None,
                        "dashboard_title": title or None,
                        "legend": target.get("legendFormat") or target.get("legend"),
                    }
                )
                if len(out) >= limit:
                    return out
        return out

    @staticmethod
    def match_panel_queries(
        query: str,
        panels: list[dict[str, Any]],
        *,
        limit: int = 3,
    ) -> list[dict[str, Any]]:
        """Score digested panel PromQL against the user ask; return best matches."""
        q = (query or "").lower()
        q_words = set(re.findall(r"[a-z0-9_]+", q))
        scored: list[tuple[float, dict[str, Any]]] = []
        for panel in panels:
            if not isinstance(panel, dict):
                continue
            expr = str(panel.get("expr") or "").strip()
            if not expr:
                continue
            title = str(panel.get("title") or "")
            blob = f"{title} {expr} {panel.get('legend') or ''}".lower()
            t_words = set(re.findall(r"[a-z0-9_]+", title.lower()))
            score = float(len(q_words & t_words))
            if "latency" in q or "p95" in q or "p99" in q or "slow" in q:
                if "histogram_quantile" in blob or "duration" in blob or "latency" in blob:
                    score += 3
            if _ROUTE_ASK_RE.search(q):
                if any(k in blob for k in ("handler", "path", "route", "endpoint")):
                    score += 3
                if "by (le," in blob.replace(" ", "") or "by(le," in blob.replace(" ", ""):
                    score += 2
            if "error" in q or "5xx" in q:
                if "5.." in expr or "error" in blob:
                    score += 2
            if "request" in q_words and ("request" in blob or "http_" in blob):
                score += 1
            if score > 0:
                scored.append((score, panel))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [p for _, p in scored[:limit]]

    @staticmethod
    def _extract_http_path(query: str) -> str | None:
        """Best-effort HTTP path from the user question (e.g. /api/tasks/{task_id})."""
        q = query or ""
        candidates = [m.group(1) for m in _HTTP_PATH_RE.finditer(q)]
        if not candidates:
            return None
        ranked = sorted(
            (c for c in candidates if len(c) >= 4 and c.count("/") >= 1),
            key=len,
            reverse=True,
        )
        return ranked[0] if ranked else None

    @staticmethod
    def _path_matcher(path: str) -> str:
        """PromQL regex for a route template — brace params become wildcards."""
        escaped = re.escape(path)
        return re.sub(r"\\\{[^}]+\\\}", r"[^/]+", escaped)

    @staticmethod
    def _resolve_datasource_uid(
        binding: Any | None, meta: dict[str, Any]
    ) -> str:
        candidates = []
        if binding is not None:
            candidates.append(getattr(binding, "external_resource_id", None))
        candidates.extend(
            [meta.get("datasource_uid"), meta.get("prometheus_uid")]
        )
        for raw in candidates:
            if _is_prometheus_ds_uid(raw):
                return str(raw).strip()
        return ""

    async def _prom_label_values(
        self,
        user_id: UUID,
        *,
        datasource_uid: str,
        label: str,
        matches: list[str] | None = None,
    ) -> list[str]:
        """GET /api/v1/label/{label}/values via Grafana datasource proxy."""
        creds = await self._require_creds(user_id)
        base = self.rewrite_url_for_runtime(str(creds["url"]))
        params: dict[str, Any] = {}
        if matches:
            # Prometheus accepts repeated `match[]` query params.
            params["match[]"] = matches
        try:
            async with httpx.AsyncClient(
                timeout=_QUERY_TIMEOUT_SEC, verify=bool(creds.get("verify_tls", True))
            ) as client:
                resp = await client.get(
                    f"{base}/api/datasources/proxy/uid/{datasource_uid}/api/v1/label/{label}/values",
                    params=params or None,
                    headers=self._auth_headers(str(creds.get("api_token") or "")),
                )
                if resp.status_code >= 300:
                    return []
                data = resp.json() if resp.content else {}
        except httpx.HTTPError:
            return []
        values = data.get("data") if isinstance(data, dict) else None
        if not isinstance(values, list):
            return []
        return [str(v) for v in values if v is not None]

    async def _prom_label_names(
        self,
        user_id: UUID,
        *,
        datasource_uid: str,
    ) -> list[str]:
        creds = await self._require_creds(user_id)
        base = self.rewrite_url_for_runtime(str(creds["url"]))
        try:
            async with httpx.AsyncClient(
                timeout=_QUERY_TIMEOUT_SEC, verify=bool(creds.get("verify_tls", True))
            ) as client:
                resp = await client.get(
                    f"{base}/api/datasources/proxy/uid/{datasource_uid}/api/v1/labels",
                    headers=self._auth_headers(str(creds.get("api_token") or "")),
                )
                if resp.status_code >= 300:
                    return []
                data = resp.json() if resp.content else {}
        except httpx.HTTPError:
            return []
        values = data.get("data") if isinstance(data, dict) else None
        if not isinstance(values, list):
            return []
        return [str(v) for v in values if v]

    @staticmethod
    def _score_metric_name(name: str, *, query: str) -> float:
        """Rank catalog metric names for the user question (no hard allow-list)."""
        n = (name or "").lower()
        q = (query or "").lower()
        score = 0.0
        wants_latency = bool(re.search(r"\b(latency|p95|p99|slow|duration)\b", q))
        wants_5xx = bool(re.search(r"\b(error|5xx|5\d\d|fail|slo)\b", q))
        wants_cpu = bool(re.search(r"\b(cpu|saturat)\b", q))
        wants_mem = bool(re.search(r"\b(memory|mem)\b", q))
        if wants_latency and any(t in n for t in ("duration", "latency", "bucket", "seconds")):
            score += 5
        if wants_5xx and any(t in n for t in ("request", "http", "server", "error", "response")):
            score += 4
        if wants_cpu and "cpu" in n:
            score += 5
        if wants_mem and ("memory" in n or "mem" in n):
            score += 5
        if any(t in n for t in ("http", "request", "nginx", "istio", "envoy")):
            score += 2
        if n.endswith("_total") or n.endswith("_count"):
            score += 1
        if n.endswith("_bucket"):
            score += 0.5 if wants_latency else -0.5
        # Prefer application signals over scrape internals.
        if any(t in n for t in ("scrape_", "prometheus_", "go_gc_", "process_resident")):
            score -= 2
        return score

    def _pick_from_catalog(
        self,
        catalog: list[str],
        *,
        query: str,
        hints: tuple[str, ...],
        limit: int = 4,
    ) -> list[str]:
        present = {c.lower(): c for c in catalog}
        picked: list[str] = []
        for hint in hints:
            real = present.get(hint.lower())
            if real and real not in picked:
                picked.append(real)
        ranked = sorted(
            catalog,
            key=lambda n: GrafanaService._score_metric_name(n, query=query),
            reverse=True,
        )
        for name in ranked:
            if name not in picked and GrafanaService._score_metric_name(name, query=query) > 0:
                picked.append(name)
            if len(picked) >= limit:
                break
        return picked[:limit]

    @staticmethod
    def trim_prom_vocab(
        metric_names: list[str],
        label_names: list[str],
        *,
        max_metrics: int = _VOCAB_METRIC_CAP,
        max_labels: int = _VOCAB_LABEL_CAP,
    ) -> dict[str, list[str]]:
        """Keep a compact vocab for binding meta — score-ranked, not a dump of the TSDB."""
        ranked = sorted(
            dict.fromkeys(str(m) for m in metric_names if m),
            key=lambda n: GrafanaService._score_metric_name(
                n, query="http error latency cpu memory request"
            ),
            reverse=True,
        )
        # Prefer labels that help path/status joins; keep the rest if room.
        labels_all = list(dict.fromkeys(str(l) for l in label_names if l))
        preferred = [l for l in labels_all if l.lower() in {
            *{h.lower() for h in _ROUTE_LABEL_HINTS},
            *{h.lower() for h in _STATUS_LABEL_HINTS},
            "job",
            "service",
            "instance",
            "le",
            "method",
            "code",
        }]
        rest = [l for l in labels_all if l not in preferred]
        labels = (preferred + rest)[:max_labels]
        return {
            "metrics": ranked[:max_metrics],
            "labels": labels,
        }

    async def snapshot_prom_context(
        self,
        user_id: UUID,
        *,
        datasource_uid: str,
    ) -> dict[str, Any]:
        """Durable snapshot for sync: vocab + dashboard titles + panel PromQL (capped)."""
        metrics_raw = await self._prom_label_values(
            user_id, datasource_uid=datasource_uid, label="__name__"
        )
        labels_raw = await self._prom_label_names(user_id, datasource_uid=datasource_uid)
        vocab = self.trim_prom_vocab(metrics_raw, labels_raw)
        dashboards: list[dict[str, Any]] = []
        panel_queries: list[dict[str, Any]] = []
        try:
            listed = await self.list_dashboards(user_id, limit=_DASHBOARD_DIGEST_CAP)
            for d in listed:
                dashboards.append(
                    {
                        "uid": d.get("uid"),
                        "title": d.get("title"),
                        "url": d.get("url"),
                    }
                )
            for d in listed[:_DASHBOARD_DETAIL_CAP]:
                uid = str(d.get("uid") or "")
                if not uid:
                    continue
                payload = await self.get_dashboard(user_id, uid=uid)
                if not payload:
                    continue
                panel_queries.extend(
                    self.extract_panel_queries(
                        payload,
                        dashboard_uid=uid,
                        dashboard_title=str(d.get("title") or ""),
                        limit=max(4, _PANEL_QUERY_CAP // max(1, _DASHBOARD_DETAIL_CAP)),
                    )
                )
                if len(panel_queries) >= _PANEL_QUERY_CAP:
                    break
        except ValidationError:
            pass
        return {
            "metrics": vocab["metrics"],
            "labels": vocab["labels"],
            "metric_count_seen": len(metrics_raw),
            "label_count_seen": len(labels_raw),
            "dashboards": dashboards,
            "panel_queries": panel_queries[:_PANEL_QUERY_CAP],
        }

    def _status_selector(self, status_labels: list[str]) -> str:
        """Build a soft 5xx matcher against whichever status label exists."""
        parts = [f'{lab}=~"5.."' for lab in status_labels[:3]]
        return ",".join(parts) if parts else 'status=~"5.."'

    def _promql_for_query(
        self,
        query: str,
        custom: str | None = None,
        *,
        metric_names: list[str] | None = None,
        label_names: list[str] | None = None,
    ) -> list[tuple[str, str]]:
        """Build candidate PromQL from catalog (+ optional custom), not a fixed set."""
        probes: list[tuple[str, str]] = []
        if custom and custom.strip():
            # Custom is preferred, not exclusive — keep discovery fallbacks after it.
            probes.append(("custom", custom.strip()))

        catalog = list(metric_names or [])
        labels = {str(l).lower() for l in (label_names or [])}
        route_labels = [h for h in _ROUTE_LABEL_HINTS if h.lower() in labels] or list(
            _ROUTE_LABEL_HINTS[:3]
        )
        status_labels = [h for h in _STATUS_LABEL_HINTS if h.lower() in labels] or ["status"]
        status_sel = self._status_selector(status_labels)

        q = (query or "").lower()
        wants_count = bool(
            re.search(r"\b(how many|count|number of|recorded|total)\b", q)
            and re.search(r"\b(5xx|5\d\d|error|errors)\b", q)
        )
        wants_5xx = bool(re.search(r"\b(error|5xx|5\d\d|fail|slo)\b", q))
        wants_latency = bool(re.search(r"\b(latency|p95|p99|slow|duration|histogram)\b", q))
        wants_cpu = bool(re.search(r"\b(cpu|saturat)\b", q))
        wants_by_route = bool(_ROUTE_ASK_RE.search(q))
        # Lifetime / cumulative request totals ("recorded so far", "total count").
        wants_request_total = bool(
            re.search(r"\b(how many|count|number of|recorded|total)\b", q)
            and re.search(r"\b(request|requests)\b", q)
            and not wants_5xx
        )

        counters = self._pick_from_catalog(
            catalog or list(_FALLBACK_HTTP_COUNTERS),
            query=query,
            hints=_FALLBACK_HTTP_COUNTERS,
        ) or list(_FALLBACK_HTTP_COUNTERS)[:3]
        buckets = self._pick_from_catalog(
            catalog or list(_FALLBACK_LATENCY_BUCKETS),
            query=query,
            hints=_FALLBACK_LATENCY_BUCKETS,
            limit=3,
        ) or list(_FALLBACK_LATENCY_BUCKETS)[:2]
        cpus = self._pick_from_catalog(
            catalog or list(_FALLBACK_CPU),
            query=query,
            hints=_FALLBACK_CPU,
            limit=2,
        ) or list(_FALLBACK_CPU)[:1]

        path = self._extract_http_path(query)
        matcher = self._path_matcher(path) if path else None

        def _add(label: str, expr: str) -> None:
            if (label, expr) not in probes:
                probes.append((label, expr))

        if wants_latency:
            for b in buckets:
                if wants_by_route:
                    for lab in route_labels[:3]:
                        _add(
                            f"latency_p95_by_{lab}:{b}",
                            (
                                f"histogram_quantile(0.95, "
                                f"sum(rate({b}[5m])) by (le, {lab}))"
                            ),
                        )
                _add(
                    f"latency_p95:{b}",
                    f"histogram_quantile(0.95, sum(rate({b}[5m])) by (le))",
                )
        if wants_cpu:
            for c in cpus:
                _add(f"cpu:{c}", f"avg(rate({c}[5m]))")

        for counter in counters:
            if wants_request_total:
                # Counter current value ≈ "recorded so far" (since process start / last reset).
                _add(f"request_total:{counter}", f"sum({counter})")
                if matcher:
                    for lab in route_labels[:4]:
                        _add(
                            f"request_total_by_{lab}:{counter}",
                            f'sum({counter}{{{lab}=~"{matcher}"}})',
                        )
                _add(
                    f"request_increase_1h:{counter}",
                    f"sum(increase({counter}[1h]))",
                )
            if wants_5xx:
                if wants_count:
                    _add(
                        f"5xx_count_1h:{counter}",
                        f"sum(increase({counter}{{{status_sel}}}[1h]))",
                    )
                _add(
                    f"error_rate:{counter}",
                    (
                        f"sum(rate({counter}{{{status_sel}}}[5m])) / "
                        f"clamp_min(sum(rate({counter}[5m])), 1e-9)"
                    ),
                )
                if matcher:
                    for lab in route_labels[:4]:
                        _add(
                            f"5xx_count_1h_by_{lab}:{counter}",
                            (
                                f'sum(increase({counter}{{{status_sel},'
                                f'{lab}=~"{matcher}"}}[1h]))'
                            ),
                        )
            _add(f"request_rate:{counter}", f"sum(rate({counter}[5m]))")

        if not wants_latency and not wants_5xx and not wants_cpu and not wants_request_total:
            # Generic ask — surface a little of each family discovered.
            for b in buckets[:1]:
                _add(
                    f"latency_p95:{b}",
                    f"histogram_quantile(0.95, sum(rate({b}[5m])) by (le))",
                )
            for counter in counters[:2]:
                _add(f"request_rate:{counter}", f"sum(rate({counter}[5m]))")
                _add(
                    f"error_rate:{counter}",
                    (
                        f"sum(rate({counter}{{{status_sel}}}[5m])) / "
                        f"clamp_min(sum(rate({counter}[5m])), 1e-9)"
                    ),
                )
            for c in cpus[:1]:
                _add(f"cpu:{c}", f"avg(rate({c}[5m]))")

        return probes

    @staticmethod
    def _finite_float(raw: Any) -> float | None:
        """Parse Prometheus sample values; drop NaN/Inf (common on sparse histograms)."""
        try:
            val = float(raw)
        except (TypeError, ValueError):
            return None
        if val != val or val in (float("inf"), float("-inf")):  # NaN / Inf
            return None
        return val

    async def query_prometheus(
        self,
        user_id: UUID,
        *,
        datasource_uid: str,
        promql: str,
        range_seconds: int = 3600,
        step_seconds: int = 60,
        creds: dict[str, Any] | None = None,
        instant: bool = False,
    ) -> dict[str, Any]:
        resolved = creds or await self._require_creds(user_id)
        uid = (datasource_uid or "").strip()
        if not _is_prometheus_ds_uid(uid):
            raise ValidationError("Grafana Prometheus datasource uid is required")
        expr = (promql or "").strip()
        if not expr:
            raise ValidationError("PromQL expression is required")
        base = self.rewrite_url_for_runtime(str(resolved["url"]))
        end = int(time.time())
        try:
            async with httpx.AsyncClient(
                timeout=_QUERY_TIMEOUT_SEC, verify=bool(resolved.get("verify_tls", True))
            ) as client:
                if instant:
                    resp = await client.get(
                        f"{base}/api/datasources/proxy/uid/{uid}/api/v1/query",
                        params={"query": expr, "time": end},
                        headers=self._auth_headers(str(resolved.get("api_token") or "")),
                    )
                else:
                    start = end - max(60, min(int(range_seconds), 7 * 24 * 3600))
                    step = max(15, min(int(step_seconds), 3600))
                    resp = await client.get(
                        f"{base}/api/datasources/proxy/uid/{uid}/api/v1/query_range",
                        params={"query": expr, "start": start, "end": end, "step": step},
                        headers=self._auth_headers(str(resolved.get("api_token") or "")),
                    )
                if resp.status_code >= 300:
                    raise ValidationError(
                        f"Grafana Prometheus query failed (HTTP {resp.status_code}): "
                        f"{(resp.text or '')[:180]}"
                    )
                data = resp.json()
        except ValidationError:
            raise
        except httpx.HTTPError as exc:
            raise ValidationError(
                f"Grafana Prometheus query network error: {_exc_detail(exc)}"
            ) from exc
        return data if isinstance(data, dict) else {"data": data}

    @staticmethod
    def summarize_query_range(payload: dict[str, Any], *, label: str) -> dict[str, Any]:
        """Collapse a Prometheus query_range/query response into a small chat-friendly dict."""
        status = payload.get("status")
        result = ((payload.get("data") or {}) if isinstance(payload.get("data"), dict) else {}).get(
            "result"
        ) or []
        series: list[dict[str, Any]] = []
        # Collect enough series to rank (per-handler latency can return many).
        for item in result[:40]:
            if not isinstance(item, dict):
                continue
            nums: list[float] = []
            # Instant vector: value=[ts, "0.09"]; range matrix: values=[[ts,v],...]
            if item.get("value") is not None and not item.get("values"):
                parsed = GrafanaService._finite_float(
                    (item.get("value") or [None, None])[1]
                )
                if parsed is not None:
                    nums.append(parsed)
                values_len = 1 if parsed is not None else 0
            else:
                values = item.get("values") or []
                for pair in values:
                    try:
                        parsed = GrafanaService._finite_float(pair[1])
                    except (TypeError, IndexError):
                        parsed = None
                    if parsed is not None:
                        nums.append(parsed)
                values_len = len(values)
            if not nums:
                continue  # skip all-NaN / empty — they read as last=None and invite Shell curls
            last = nums[-1]
            first = nums[0]
            metric = item.get("metric") or {}
            entry: dict[str, Any] = {
                "metric": metric,
                "last": last,
                "points": values_len,
            }
            entry["min"] = min(nums)
            entry["max"] = max(nums)
            entry["avg"] = sum(nums) / len(nums)
            if first is not None and last is not None:
                entry["delta"] = last - first
            series.append(entry)
        # Highest/current first so "which route is slowest" is obvious in the pack.
        series.sort(
            key=lambda s: float(s["last"]) if isinstance(s.get("last"), (int, float)) else float("-inf"),
            reverse=True,
        )
        series = series[:8]
        last_overall = series[0]["last"] if series else None
        return {
            "label": label,
            "status": status,
            "series_count": len(series),
            "series": series,
            "last": last_overall,
        }

    @staticmethod
    def _widen_rate_window(expr: str, *, window: str = "5m") -> str:
        """Bump tiny rate/increase windows so sparse histograms yield finite quantiles."""
        return re.sub(
            r"\[(\d+)(s|m)\]",
            lambda m: f"[{window}]"
            if (m.group(2) == "s" and int(m.group(1)) < 300)
            or (m.group(2) == "m" and int(m.group(1)) < 5)
            else m.group(0),
            expr,
            count=2,
        )

    @staticmethod
    def _series_useful(summary: dict[str, Any]) -> bool:
        if summary.get("error"):
            return False
        if int(summary.get("series_count") or 0) <= 0:
            return False
        # All-null last values are not useful evidence.
        for s in summary.get("series") or []:
            if isinstance(s, dict) and GrafanaService._finite_float(s.get("last")) is not None:
                return True
        return False

    @staticmethod
    def wants_dashboard_inventory(query: str) -> bool:
        """True when the ask is about provisioned dashboards (title/UID/panels), not live values."""
        q = query or ""
        if GrafanaService.wants_datasource_health(q):
            return False  # health API asks are not dashboard inventory
        if not re.search(r"\bdashboard", q, re.I):
            # Require the word dashboard — "grafana" alone + "uid" in an API path is not inventory.
            return False
        return bool(_DASHBOARD_INVENTORY_RE.search(q))

    @staticmethod
    def wants_datasource_health(query: str) -> bool:
        """True when the ask is Grafana datasource health (/api/datasources/.../health)."""
        return bool(_DATASOURCE_HEALTH_RE.search(query or ""))

    @staticmethod
    def extract_datasource_uid_from_query(query: str) -> str | None:
        m = _DATASOURCE_UID_IN_PATH_RE.search(query or "")
        if not m:
            return None
        uid = (m.group(1) or "").strip()
        return uid or None

    @staticmethod
    def metrics_bundle_status(bundle: dict[str, Any]) -> str:
        """Shared status for pack/LIVE METRICS across chat, MCP, and hooks."""
        live = list(bundle.get("live_metrics") or [])
        live_ok = bool(live) and not bundle.get("live_error")
        if live_ok:
            # Only "live" when at least one finite last value exists.
            useful = any(
                isinstance(s, dict)
                and not s.get("error")
                and GrafanaService._series_useful(s)
                for s in live
            )
            if useful:
                return "live_metrics"
        if bundle.get("alerts"):
            return "alerts_only"
        if bundle.get("datasource_health"):
            return "datasource_health"
        if (
            bundle.get("dashboards")
            or bundle.get("matched_panels")
            or bundle.get("panel_queries")
        ):
            return "dashboard_digest"
        if bundle.get("connected") is False or (
            bundle.get("live_error")
            and "not connected" in str(bundle.get("live_error") or "").lower()
        ):
            return "not_connected"
        if bundle.get("live_error"):
            return "error"
        return "empty"

    async def query_metrics_for_project(
        self,
        session: AsyncSession,
        *,
        user_id: UUID,
        project_id: UUID,
        query: str,
        limit: int | None = None,
        promql: str | None = None,
    ) -> dict[str, Any]:
        """Live PromQL via bound Prometheus datasource, plus recent alerts.

        Prefers: explicit promql → matching digested dashboard panels → heuristic
        probes from the live/cached metric catalog.

        Dashboard inventory asks (title/UID/panels) return digested dashboards and
        panel_queries without burning PromQL round-trips when digests exist.
        """
        from app.repositories.work_repository import ProjectBindingRepository

        bindings = await ProjectBindingRepository(session).get_for_project(
            project_id, provider=PROVIDER
        )
        # Prefer a binding that points at a real Prometheus DS over alerts-only.
        binding = None
        for b in bindings:
            meta_b = dict(b.external_meta_json or {})
            if self._resolve_datasource_uid(b, meta_b):
                binding = b
                break
        if binding is None and bindings:
            binding = bindings[0]
        meta = dict(binding.external_meta_json or {}) if binding else {}
        ds_uid = self._resolve_datasource_uid(binding, meta)
        # Caller promql wins; else binding default_promql is a soft hint inside probes.
        explicit_promql = (promql or "").strip() or None
        custom_promql = explicit_promql or meta.get("default_promql")
        dashboard_url = meta.get("dashboard_url") or meta.get("site_url")
        alerts = await self.list_recent_alerts(session, project_id=project_id, limit=8)
        wants_by_route = bool(_ROUTE_ASK_RE.search(query or ""))
        health_ask = self.wants_datasource_health(query)
        inventory = self.wants_dashboard_inventory(query)
        dashboards = list(
            meta.get("dashboards") if isinstance(meta.get("dashboards"), list) else []
        )
        panel_rows = list(
            meta.get("panel_queries")
            if isinstance(meta.get("panel_queries"), list)
            else []
        )
        # Prefer binder credentials (owner who connected Grafana).
        cred_user_id = binding.user_id if binding is not None else user_id
        datasource_health: list[dict[str, Any]] = []
        datasources_listed: list[dict[str, Any]] = []

        # Datasource health asks: hit Grafana's /api/datasources/uid/{uid}/health
        # with Prism's token so clients never Shell-curl localhost:3001 + .env tokens.
        if health_ask:
            live_error_health: str | None = None
            try:
                datasources_listed = await self.list_datasources(cred_user_id)
            except ValidationError as exc:
                live_error_health = str(exc)
            requested = self.extract_datasource_uid_from_query(query)
            # Resolve friendly names (e.g. path uid "Prometheus") to real UIDs.
            uid_candidates: list[str] = []
            if requested:
                uid_candidates.append(requested)
                for d in datasources_listed:
                    if str(d.get("uid") or "") == requested:
                        break
                    if str(d.get("name") or "").lower() == requested.lower():
                        uid_candidates.append(str(d.get("uid")))
                        break
            if ds_uid and ds_uid not in uid_candidates:
                uid_candidates.append(ds_uid)
            if not uid_candidates:
                for d in datasources_listed:
                    if "prometheus" in str(d.get("type") or "").lower():
                        uid_candidates.append(str(d.get("uid")))
                        break
            seen_uid: set[str] = set()
            for uid in uid_candidates:
                if not uid or uid in seen_uid:
                    continue
                seen_uid.add(uid)
                try:
                    datasource_health.append(
                        await self.check_datasource_health(cred_user_id, datasource_uid=uid)
                    )
                except ValidationError as exc:
                    datasource_health.append(
                        {
                            "uid": uid,
                            "http_status": None,
                            "status": "error",
                            "message": str(exc),
                            "endpoint": f"/api/datasources/uid/{uid}/health",
                            "ok": False,
                        }
                    )
            if live_error_health and not datasource_health:
                datasource_health.append(
                    {
                        "uid": requested or ds_uid or "?",
                        "http_status": None,
                        "status": "error",
                        "message": live_error_health,
                        "endpoint": "/api/datasources/uid/.../health",
                        "ok": False,
                    }
                )

        # Inventory with empty binding digests: live-list dashboards so we don't
        # fall through to git/JSON or an empty LIVE METRICS section.
        if inventory and not dashboards:
            try:
                listed = await self.list_dashboards(cred_user_id, limit=_DASHBOARD_DIGEST_CAP)
                dashboards = [
                    {"uid": d.get("uid"), "title": d.get("title"), "url": d.get("url")}
                    for d in listed
                    if isinstance(d, dict)
                ]
                if not panel_rows:
                    for d in listed[:_DASHBOARD_DETAIL_CAP]:
                        uid = str(d.get("uid") or "")
                        if not uid:
                            continue
                        payload = await self.get_dashboard(cred_user_id, uid=uid)
                        if not payload:
                            continue
                        panel_rows.extend(
                            self.extract_panel_queries(
                                payload,
                                dashboard_uid=uid,
                                dashboard_title=str(d.get("title") or ""),
                                limit=max(
                                    4, _PANEL_QUERY_CAP // max(1, _DASHBOARD_DETAIL_CAP)
                                ),
                            )
                        )
                        if len(panel_rows) >= _PANEL_QUERY_CAP:
                            break
            except ValidationError:
                pass

        matched_panels = self.match_panel_queries(query, panel_rows, limit=3)

        live: list[dict[str, Any]] = []
        live_error: str | None = None
        catalog_note: str | None = None
        max_attempts = max(1, min(int(limit or _MAX_PROBE_ATTEMPTS), _MAX_PROBE_ATTEMPTS))
        # Health / inventory: skip PromQL — answer from health cards or dashboard digests.
        skip_promql = (
            (health_ask and bool(datasource_health) and not explicit_promql)
            or (
                inventory
                and not explicit_promql
                and bool(dashboards or panel_rows)
            )
        )
        if not skip_promql:
            try:
                creds = await self._require_creds(cred_user_id)
                if not ds_uid:
                    datasources = await self.list_datasources(cred_user_id)
                    prom = next(
                        (
                            d
                            for d in datasources
                            if "prometheus" in str(d.get("type") or "").lower()
                        ),
                        None,
                    )
                    if prom and _is_prometheus_ds_uid(str(prom.get("uid") or "")):
                        ds_uid = str(prom.get("uid") or "")
                if not ds_uid:
                    live_error = (
                        "No Prometheus datasource bound or discovered. "
                        "Bind a Prometheus datasource (not alerts-only) in Connections → Grafana."
                    )
                else:
                    cached = meta.get("prom_vocab") if isinstance(meta.get("prom_vocab"), dict) else {}
                    cached_metrics = list(cached.get("metrics") or [])
                    cached_labels = list(cached.get("labels") or [])
                    metric_names = await self._prom_label_values(
                        cred_user_id,
                        datasource_uid=ds_uid,
                        label="__name__",
                    )
                    label_names = await self._prom_label_names(
                        cred_user_id, datasource_uid=ds_uid
                    )
                    catalog_source = "live"
                    if not metric_names and cached_metrics:
                        metric_names = cached_metrics
                        label_names = label_names or cached_labels
                        catalog_source = "binding_cache"
                    elif not metric_names:
                        catalog_source = "fallback"
                    if metric_names:
                        catalog_note = (
                            f"catalog={len(metric_names)} metrics, {len(label_names)} labels "
                            f"({catalog_source})"
                        )
                    else:
                        catalog_note = "catalog unavailable; using soft fallback metric names"

                    probes: list[tuple[str, str]] = []
                    if explicit_promql:
                        probes.append(("custom", explicit_promql))
                    for panel in matched_panels:
                        title = str(panel.get("title") or "panel")[:80]
                        expr = str(panel.get("expr") or "").strip()
                        if expr:
                            # Dashboard panels often use [1m]; widen so sparse traffic
                            # still yields finite histogram_quantile values.
                            probes.append(
                                (f"panel:{title}", self._widen_rate_window(expr))
                            )
                    # Heuristic probes (skip re-adding exclusive custom when already explicit).
                    probes.extend(
                        self._promql_for_query(
                            query,
                            None if explicit_promql else custom_promql,
                            metric_names=metric_names,
                            label_names=label_names or cached_labels,
                        )
                    )
                    # Dedupe by expr preserving order.
                    seen_expr: set[str] = set()
                    deduped: list[tuple[str, str]] = []
                    for label, expr in probes:
                        if expr in seen_expr:
                            continue
                        seen_expr.add(expr)
                        deduped.append((label, expr))
                    probes = deduped

                    # "Which route is slowest right now" → instant vector (same as Prom UI).
                    prefer_instant = wants_by_route or bool(
                        re.search(r"\b(latency|p95|p99|slowest|highest|currently)\b", query or "", re.I)
                    )
                    useful = 0
                    dimensional_hit = False
                    for label, expr in probes[:max_attempts]:
                        try:
                            raw = await self.query_prometheus(
                                cred_user_id,
                                datasource_uid=ds_uid,
                                promql=expr,
                                range_seconds=int(meta.get("range_seconds") or 3600),
                                creds=creds,
                                instant=prefer_instant,
                            )
                            summary = self.summarize_query_range(raw, label=label)
                            # Range can be all-NaN on sparse histograms; retry instant once.
                            if not self._series_useful(summary) and not prefer_instant:
                                raw = await self.query_prometheus(
                                    cred_user_id,
                                    datasource_uid=ds_uid,
                                    promql=expr,
                                    creds=creds,
                                    instant=True,
                                )
                                summary = self.summarize_query_range(raw, label=label)
                            if not self._series_useful(summary):
                                continue  # don't pack empty last=None cards that invite Shell
                            live.append(summary)
                            useful += 1
                            if (
                                label.startswith("panel:")
                                or "_by_" in label
                                or "by (le," in expr.replace(" ", "")
                            ):
                                dimensional_hit = True
                            # For route/which asks, don't stop on aggregate-only p95.
                            if wants_by_route and not dimensional_hit:
                                continue
                            if useful >= 3 or (wants_by_route and dimensional_hit):
                                break
                        except ValidationError as exc:
                            live.append({"label": label, "error": str(exc)})
                    live = live[:_MAX_LIVE_SERIES_KEEP]
                    if not any(self._series_useful(s) for s in live if isinstance(s, dict)):
                        if not live_error:
                            live_error = (
                                "PromQL probes returned no finite series. Metric names or "
                                "status/route labels may differ, or the window had no traffic."
                            )
            except ValidationError as exc:
                live_error = str(exc)
        elif health_ask:
            catalog_note = (
                f"datasource_health={len(datasource_health)} check(s); "
                f"{len(datasources_listed)} datasource(s) listed (PromQL skipped)"
            )
        elif inventory:
            catalog_note = (
                f"dashboard_digest={len(dashboards)} dashboards, "
                f"{len(panel_rows)} panel queries (inventory; PromQL skipped)"
            )

        panel_cap = _PANEL_QUERY_CAP if inventory else min(12, _PANEL_QUERY_CAP)
        return {
            "provider": PROVIDER,
            "datasource_uid": ds_uid or None,
            "dashboard_url": dashboard_url,
            "live_metrics": live,
            "live_error": live_error,
            "alerts": alerts,
            "dashboards": dashboards[:_DASHBOARD_DIGEST_CAP],
            "matched_panels": matched_panels[:3],
            "panel_queries": panel_rows[:panel_cap],
            "datasource_health": datasource_health,
            "datasources": [
                {
                    "uid": d.get("uid"),
                    "name": d.get("name"),
                    "type": d.get("type"),
                    "url": d.get("url"),
                }
                for d in datasources_listed[:12]
            ],
            "binding_id": str(binding.id) if binding else None,
            "catalog_note": catalog_note,
            "cred_user_id": str(cred_user_id),
            "inventory": inventory,
            "health_ask": health_ask,
        }

    async def list_recent_alerts(
        self,
        session: AsyncSession,
        *,
        project_id: UUID,
        limit: int = 8,
    ) -> list[dict[str, Any]]:
        """Return recent Grafana alert work entities for metrics/incident context."""
        rows = await WorkEntityRepository(session).list_for_project(
            project_id,
            entity_type=WorkEntityType.ALERT.value,
            limit=max(limit * 3, 24),
        )
        if not rows:
            rows = await WorkEntityRepository(session).list_for_project(
                project_id,
                limit=max(limit * 3, 24),
            )
        out: list[dict[str, Any]] = []
        for row in rows:
            if row.provider != WorkProvider.GRAFANA.value and row.provider != PROVIDER:
                continue
            meta = row.metadata_json if isinstance(row.metadata_json, dict) else {}
            out.append(
                {
                    "title": row.title,
                    "status": row.status,
                    "external_id": row.external_id,
                    "external_url": row.external_url
                    or meta.get("dashboardURL")
                    or meta.get("dashboard_url")
                    or meta.get("ruleUrl"),
                    "updated_at": (
                        row.source_updated_at.isoformat()
                        if getattr(row, "source_updated_at", None)
                        else None
                    ),
                    "state": meta.get("state") or row.status,
                }
            )
            if len(out) >= limit:
                break
        return out
