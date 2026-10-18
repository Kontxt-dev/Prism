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

# Default PromQL probes when the binding has no custom query.
_DEFAULT_METRIC_PROBES: list[tuple[str, str]] = [
    (
        "http_latency_p95",
        'histogram_quantile(0.95, sum(rate(http_request_duration_seconds_bucket[5m])) by (le))',
    ),
    (
        "http_request_rate",
        "sum(rate(http_requests_total[5m]))",
    ),
    (
        "http_error_rate",
        'sum(rate(http_requests_total{status=~"5.."}[5m])) / clamp_min(sum(rate(http_requests_total[5m])), 1e-9)',
    ),
    (
        "process_cpu",
        "avg(rate(process_cpu_seconds_total[5m]))",
    ),
]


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
            }
        try:
            creds = self._decode_credentials(active)
        except ValidationError:
            creds = {"mode": "webhook", "url": ""}
        mode = str(creds.get("mode") or "webhook")
        login = active.external_login
        if mode == "api" and creds.get("url"):
            login = login or self.instance_identity(str(creds["url"]))
        return {
            "provider": PROVIDER,
            "configured": True,
            "connected": True,
            "login": login,
            "scopes": None,
            "mode": mode,
            "webhook_configured": webhook_ok,
            "instance_url": creds.get("url") or None,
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

    def _promql_for_query(self, query: str, custom: str | None = None) -> list[tuple[str, str]]:
        if custom and custom.strip():
            return [("custom", custom.strip())]
        q = (query or "").lower()
        probes = list(_DEFAULT_METRIC_PROBES)
        if re.search(r"\b(latency|p95|p99|slow|duration)\b", q):
            probes = [probes[0], probes[1], probes[2]]
        elif re.search(r"\b(cpu|saturat)\b", q):
            probes = [probes[3], probes[1]]
        elif re.search(r"\b(error|5xx|fail|slo)\b", q):
            probes = [probes[2], probes[1], probes[0]]
        return probes

    async def query_prometheus(
        self,
        user_id: UUID,
        *,
        datasource_uid: str,
        promql: str,
        range_seconds: int = 3600,
        step_seconds: int = 60,
    ) -> dict[str, Any]:
        creds = await self._require_creds(user_id)
        uid = (datasource_uid or "").strip()
        if not uid:
            raise ValidationError("Grafana Prometheus datasource uid is required")
        expr = (promql or "").strip()
        if not expr:
            raise ValidationError("PromQL expression is required")
        base = self.rewrite_url_for_runtime(str(creds["url"]))
        end = int(time.time())
        start = end - max(60, min(int(range_seconds), 7 * 24 * 3600))
        step = max(15, min(int(step_seconds), 3600))
        try:
            async with httpx.AsyncClient(
                timeout=_QUERY_TIMEOUT_SEC, verify=bool(creds.get("verify_tls", True))
            ) as client:
                resp = await client.get(
                    f"{base}/api/datasources/proxy/uid/{uid}/api/v1/query_range",
                    params={"query": expr, "start": start, "end": end, "step": step},
                    headers=self._auth_headers(str(creds.get("api_token") or "")),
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
        """Collapse a Prometheus query_range response into a small chat-friendly dict."""
        status = payload.get("status")
        result = ((payload.get("data") or {}) if isinstance(payload.get("data"), dict) else {}).get(
            "result"
        ) or []
        series: list[dict[str, Any]] = []
        for item in result[:5]:
            if not isinstance(item, dict):
                continue
            values = item.get("values") or []
            last = None
            if values:
                try:
                    last = float(values[-1][1])
                except (TypeError, ValueError, IndexError):
                    last = str(values[-1][1]) if values[-1] else None
            metric = item.get("metric") or {}
            series.append(
                {
                    "metric": metric,
                    "last": last,
                    "points": len(values),
                }
            )
        return {
            "label": label,
            "status": status,
            "series_count": len(result) if isinstance(result, list) else 0,
            "series": series,
        }

    async def query_metrics_for_project(
        self,
        session: AsyncSession,
        *,
        user_id: UUID,
        project_id: UUID,
        query: str,
        limit: int = 4,
    ) -> dict[str, Any]:
        """Live PromQL via bound Prometheus datasource, plus recent alerts."""
        from app.repositories.work_repository import ProjectBindingRepository

        bindings = await ProjectBindingRepository(session).get_for_project(
            project_id, provider=PROVIDER
        )
        binding = bindings[0] if bindings else None
        meta = dict(binding.external_meta_json or {}) if binding else {}
        ds_uid = (
            (binding.external_resource_id if binding else None)
            or meta.get("datasource_uid")
            or meta.get("prometheus_uid")
            or ""
        )
        custom_promql = meta.get("default_promql")
        dashboard_url = meta.get("dashboard_url") or meta.get("site_url")
        alerts = await self.list_recent_alerts(session, project_id=project_id, limit=8)

        live: list[dict[str, Any]] = []
        live_error: str | None = None
        # Use binder credentials when a project binding exists (same as log sync/live).
        cred_user_id = binding.user_id if binding is not None else user_id
        try:
            await self._require_creds(cred_user_id)
            if not ds_uid:
                # Auto-pick first prometheus datasource when unbound.
                datasources = await self.list_datasources(cred_user_id)
                prom = next(
                    (d for d in datasources if "prometheus" in str(d.get("type") or "").lower()),
                    datasources[0] if datasources else None,
                )
                if prom:
                    ds_uid = str(prom.get("uid") or "")
            if ds_uid:
                for label, expr in self._promql_for_query(query, custom_promql)[:limit]:
                    try:
                        raw = await self.query_prometheus(
                            cred_user_id,
                            datasource_uid=ds_uid,
                            promql=expr,
                            range_seconds=int(meta.get("range_seconds") or 3600),
                        )
                        live.append(self.summarize_query_range(raw, label=label))
                    except ValidationError as exc:
                        live.append({"label": label, "error": str(exc)})
            else:
                live_error = "No Prometheus datasource bound or discovered"
        except ValidationError as exc:
            live_error = str(exc)

        return {
            "provider": PROVIDER,
            "datasource_uid": ds_uid or None,
            "dashboard_url": dashboard_url,
            "live_metrics": live,
            "live_error": live_error,
            "alerts": alerts,
            "binding_id": str(binding.id) if binding else None,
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
