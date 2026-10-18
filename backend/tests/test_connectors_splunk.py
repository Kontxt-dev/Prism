from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import httpx
import pytest

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.enums import WorkEntityType, WorkProvider
from app.core.exceptions import ValidationError
from app.core.token_crypto import decrypt_secret, encrypt_secret
from app.db.models.oauth_connection import OAuthConnection
from app.db.models.project_binding import ProjectBinding
from app.intelligence.query_classify import QueryClass, classify_query
from app.intelligence.query_intent import plan_intent_heuristic
from app.work.adapters.splunk.normalizer import SplunkNormalizer
from app.work.adapters.splunk.service import SplunkService, to_splunk_earliest
from app.work.adapters.splunk.signatures import digests_from_raw_results
from app.work.recall.event_resolver import EventResolver, _time_range_gte


def _mock_response(status_code: int, payload: dict | list) -> httpx.Response:
    return httpx.Response(
        status_code, json=payload, request=httpx.Request("GET", "http://splunk")
    )


@pytest.mark.asyncio
async def test_ping_and_connect_encrypts_token() -> None:
    repo = MagicMock()
    saved = OAuthConnection(
        user_id=uuid4(),
        provider="splunk",
        access_token_enc="pending",
        external_login="splunk-host",
        provider_account_id="localhost:8089",
        is_active=True,
    )

    async def upsert(connection: OAuthConnection) -> OAuthConnection:
        saved.access_token_enc = connection.access_token_enc
        saved.external_login = connection.external_login
        saved.provider_account_id = connection.provider_account_id
        return saved

    repo.upsert_connection = AsyncMock(side_effect=upsert)
    service = SplunkService(repo)

    with patch.object(
        SplunkService,
        "ping",
        AsyncMock(
            return_value={
                "server_name": "splunk-dev",
                "version": "9.1.0",
                "url": "https://localhost:8089",
            }
        ),
    ):
        conn = await service.connect(
            user_id=uuid4(),
            url="https://localhost:8089",
            token="secret-token",
            verify_tls=False,
        )

    decoded = json.loads(decrypt_secret(conn.access_token_enc))
    assert decoded["token"] == "secret-token"
    assert decoded["url"] == "https://localhost:8089"
    assert conn.external_login == "splunk-dev"
    assert "secret-token" not in (conn.external_login or "")


@pytest.mark.asyncio
async def test_list_indexes_maps_entries() -> None:
    repo = MagicMock()
    user_id = uuid4()
    conn = OAuthConnection(
        user_id=user_id,
        provider="splunk",
        access_token_enc=encrypt_secret(
            json.dumps(
                {"url": "https://splunk:8089", "token": "t", "verify_tls": False}
            )
        ),
        is_active=True,
    )
    repo.get_by_provider = AsyncMock(return_value=conn)
    service = SplunkService(repo)

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def get(self, url, params=None, headers=None):
            assert "/services/data/indexes" in url
            return _mock_response(
                200,
                {
                    "entry": [
                        {"name": "_internal", "content": {"totalEventCount": 99}},
                        {
                            "name": "main",
                            "content": {"totalEventCount": "1500", "datatype": "event"},
                        },
                    ]
                },
            )

    with patch("app.work.adapters.splunk.service.httpx.AsyncClient", FakeClient):
        rows = await service.list_indexes(user_id)

    assert len(rows) == 1
    assert rows[0]["name"] == "main"
    assert rows[0]["docs"] == 1500


@pytest.mark.asyncio
async def test_oneshot_builds_spl_with_earliest_and_terms() -> None:
    repo = MagicMock()
    user_id = uuid4()
    conn = OAuthConnection(
        user_id=user_id,
        provider="splunk",
        access_token_enc=encrypt_secret(
            json.dumps(
                {"url": "https://splunk:8089", "token": "t", "verify_tls": False}
            )
        ),
        is_active=True,
    )
    repo.get_by_provider = AsyncMock(return_value=conn)
    service = SplunkService(repo)
    captured: dict = {}

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def post(self, url, headers=None, data=None):
            captured["url"] = url
            captured["data"] = data
            return _mock_response(
                200,
                {
                    "results": [
                        {
                            "_time": "2026-08-15T12:00:00Z",
                            "_raw": "update task failed: TimeoutError",
                            "log_level": "error",
                            "sourcetype": "fastapi:app",
                            "host": "web-1",
                        }
                    ]
                },
            )

    with patch("app.work.adapters.splunk.service.httpx.AsyncClient", FakeClient):
        rows = await service.search(
            user_id,
            index="main",
            terms="update OR task OR fail*",
            earliest=to_splunk_earliest("now-7d"),
            sourcetype="fastapi:app",
            size=40,
        )

    assert "/services/search/jobs/oneshot" in captured["url"]
    spl = captured["data"]["search"]
    assert 'index="main"' in spl
    assert 'sourcetype="fastapi:app"' in spl
    assert "earliest=-7d" in spl
    assert "latest=now" in spl
    assert "| head 40" in spl
    assert len(rows) == 1
    assert "TimeoutError" in rows[0]["_raw"]


def test_to_splunk_earliest_mapping() -> None:
    assert to_splunk_earliest("now-1h") == "-1h"
    assert to_splunk_earliest("now-15m") == "-15m"
    assert to_splunk_earliest("now-7d") == "-7d"
    assert to_splunk_earliest("now-1d/d") == "-1d@d"
    assert to_splunk_earliest("now-24h") == "-24h"


@pytest.mark.asyncio
async def test_fetch_error_sample_uses_dense_window() -> None:
    service = SplunkService(MagicMock())
    user_id = uuid4()
    captured: dict = {}

    async def fake_search(
        uid, *, index, terms, earliest="-24h", sourcetype=None, size=40
    ):
        captured.update(
            {
                "uid": uid,
                "index": index,
                "terms": terms,
                "earliest": earliest,
                "size": size,
            }
        )
        return []

    service.search = fake_search  # type: ignore[method-assign]
    await service.fetch_error_sample(user_id, index="main", size=100)
    assert captured["earliest"] == "-7d"
    assert "warn*" in captured["terms"] or "warning" in captured["terms"]
    assert "404" in captured["terms"]
    assert captured["size"] == 100


def test_normalizer_and_signatures() -> None:
    normalizer = SplunkNormalizer()
    entity = normalizer.normalize_result(
        {
            "_time": "2026-08-15T12:00:00Z",
            "_raw": "payment failed TimeoutError",
            "log_level": "error",
            "sourcetype": "checkout",
            "host": "api-1",
        },
        index="main",
    )
    assert entity.provider == "splunk"
    assert entity.entity_type == WorkEntityType.LOG.value
    assert "TimeoutError" in (entity.title or "") or "payment" in (entity.title or "")
    hit = normalizer.to_assembler_hit(entity)
    assert hit["file_path"] == "splunk-log"
    assert hit["kind"] == "log"
    assert hit["metadata"]["provider"] == "splunk"


def test_splunk_extracts_traceback_from_raw() -> None:
    normalizer = SplunkNormalizer()
    entity = normalizer.normalize_result(
        {
            "_time": "2026-08-15T12:00:00Z",
            "_raw": (
                "create failed\n"
                "Traceback (most recent call last):\n"
                '  File "app/create.py", line 9, in create\n'
                "    raise RuntimeError('boom')\n"
                "RuntimeError: boom"
            ),
            "log_level": "error",
            "sourcetype": "fastapi:app",
        },
        index="main",
    )
    assert "app/create.py" in (entity.metadata_json.get("stack_preview") or "")
    assert entity.metadata_json.get("top_file") == "app/create.py"
    hit = normalizer.to_assembler_hit(entity)
    assert hit["metadata"].get("top_file") == "app/create.py"

    digests = digests_from_raw_results(
        [
            {
                "_time": "2026-08-15T12:00:00Z",
                "_raw": "TimeoutError on charge\nFile \"pay.py\", line 1",
                "log_level": "error",
                "sourcetype": "checkout",
            }
        ],
        index="main",
        cap=100,
    )
    assert len(digests) == 1
    assert digests[0].external_id.startswith("splunk:sig:")
    body = digests[0].body_raw or ""
    assert "Error signature digest" in body
    assert "Provider: splunk" in body
    assert "TimeoutError" in body


def test_splunk_errors_yesterday_intent() -> None:
    cls = classify_query("splunk errors yesterday")
    assert cls.query_class == QueryClass.EVENT_TEMPORAL
    intent = plan_intent_heuristic(
        "splunk errors yesterday",
        has_log_binding=True,
    )
    assert intent.needs_logs is True
    assert _time_range_gte("splunk errors yesterday") == "now-1d/d"


@pytest.mark.asyncio
async def test_event_resolver_splunk_only() -> None:
    session = MagicMock()
    project_id = uuid4()
    user_id = uuid4()
    binding = ProjectBinding(
        id=uuid4(),
        user_id=user_id,
        project_id=project_id,
        provider=WorkProvider.SPLUNK.value,
        external_workspace_id="splunk:8089",
        external_resource_id="main",
        external_meta_json={"sourcetype": "fastapi:app"},
        sync_status="ready",
        is_active=True,
    )
    resolver = EventResolver(session)
    resolver._bindings.get_for_project = AsyncMock(return_value=[binding])

    async def fake_search(
        self,
        uid,
        *,
        index,
        terms,
        earliest="-24h",
        latest="now",
        sourcetype=None,
        field_filters=None,
        size=40,
    ):
        assert index == "main"
        assert earliest == "-7d"
        assert sourcetype == "fastapi:app"
        return [
            {
                "_time": "2026-08-15T12:00:00Z",
                "_raw": "update task failed",
                "log_level": "error",
                "sourcetype": "fastapi:app",
            }
        ]

    with patch.object(SplunkService, "search", fake_search):
        result = await resolver.resolve(
            project_id,
            user_id=user_id,
            query="why did update task fail in the logs recently",
            warm_cache=False,
        )

    assert result["status"] == "ok"
    assert result["hit_count"] == 1
    assert result["hits"][0]["file_path"] == "splunk-log"
    assert result["providers"][0]["provider"] == "splunk"
    assert result["providers"][0]["status"] == "ok"


@pytest.mark.asyncio
async def test_event_resolver_es_and_splunk_merge() -> None:
    session = MagicMock()
    project_id = uuid4()
    user_id = uuid4()
    es_binding = ProjectBinding(
        id=uuid4(),
        user_id=user_id,
        project_id=project_id,
        provider=WorkProvider.ELASTICSEARCH.value,
        external_workspace_id="es",
        external_resource_id="logs-*",
        external_meta_json={},
        sync_status="ready",
        is_active=True,
    )
    spl_binding = ProjectBinding(
        id=uuid4(),
        user_id=user_id,
        project_id=project_id,
        provider=WorkProvider.SPLUNK.value,
        external_workspace_id="splunk",
        external_resource_id="main",
        external_meta_json={},
        sync_status="ready",
        is_active=True,
    )
    resolver = EventResolver(session)
    resolver._bindings.get_for_project = AsyncMock(return_value=[es_binding, spl_binding])

    async def fake_es(self, *args, **kwargs):
        return {
            "hits": [
                {
                    "hit_id": "log:es:1",
                    "score": 0.9,
                    "file_path": "elasticsearch-log",
                    "kind": "log",
                    "metadata": {"provider": "elasticsearch", "timestamp": "t1"},
                }
            ],
            "status": "ok",
            "error": None,
        }

    async def fake_spl(self, *args, **kwargs):
        return {
            "hits": [
                {
                    "hit_id": "log:spl:1",
                    "score": 0.95,
                    "file_path": "splunk-log",
                    "kind": "log",
                    "metadata": {"provider": "splunk", "timestamp": "t2"},
                }
            ],
            "status": "ok",
            "error": None,
        }

    with (
        patch.object(EventResolver, "_resolve_elasticsearch", fake_es),
        patch.object(EventResolver, "_resolve_splunk", fake_spl),
    ):
        result = await resolver.resolve(
            project_id, user_id=user_id, query="errors in logs", warm_cache=False
        )

    assert result["status"] == "ok"
    assert result["hit_count"] == 2
    providers = {p["provider"] for p in result["providers"]}
    assert providers == {"elasticsearch", "splunk"}
    # Higher score first
    assert result["hits"][0]["hit_id"] == "log:spl:1"


@pytest.mark.asyncio
async def test_event_resolver_no_binding() -> None:
    session = MagicMock()
    resolver = EventResolver(session)
    resolver._bindings.get_for_project = AsyncMock(return_value=[])
    result = await resolver.resolve(uuid4(), user_id=uuid4(), query="errors in logs")
    assert result["status"] == "no_binding"
    assert result["hits"] == []


@pytest.mark.asyncio
async def test_bad_ping_does_not_upsert() -> None:
    repo = MagicMock()
    repo.upsert_connection = AsyncMock()
    service = SplunkService(repo)
    with patch.object(
        SplunkService,
        "ping",
        AsyncMock(side_effect=ValidationError("Failed to reach Splunk")),
    ):
        with pytest.raises(ValidationError):
            await service.connect(
                user_id=uuid4(),
                url="https://localhost:8089",
                token="bad",
                verify_tls=True,
            )
    repo.upsert_connection.assert_not_called()
