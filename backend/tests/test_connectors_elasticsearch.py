from __future__ import annotations

import json
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import base64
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
from app.db.models.work_entity import WorkEntity
from app.intelligence.query_classify import QueryClass, classify_query
from app.intelligence.query_planner import plan_retrieval
from app.work.adapters.elasticsearch.normalizer import ElasticsearchNormalizer
from app.work.adapters.elasticsearch.service import ElasticsearchService
from app.work.adapters.elasticsearch.signatures import cluster_hits_to_digests, digests_from_raw_hits
from app.work.recall.event_resolver import (
    EventResolver,
    _query_terms,
    _should_apply_level_filter,
    _time_range_gte,
)


def _mock_response(status_code: int, payload: dict | list) -> httpx.Response:
    return httpx.Response(status_code, json=payload, request=httpx.Request("GET", "http://es"))


@pytest.mark.asyncio
async def test_connect_encrypts_secret_and_does_not_expose_key() -> None:
    repo = MagicMock()
    saved = OAuthConnection(
        user_id=uuid4(),
        provider="elasticsearch",
        access_token_enc="pending",
        external_login="prism-es",
        provider_account_id="localhost:9200",
        is_active=True,
    )

    async def upsert(connection: OAuthConnection) -> OAuthConnection:
        saved.access_token_enc = connection.access_token_enc
        saved.external_login = connection.external_login
        saved.provider_account_id = connection.provider_account_id
        return saved

    repo.upsert_connection = AsyncMock(side_effect=upsert)
    service = ElasticsearchService(repo)

    with patch.object(
        ElasticsearchService,
        "ping",
        AsyncMock(return_value={"cluster_name": "prism-es", "version": "8.15.0"}),
    ):
        conn = await service.connect(
            user_id=uuid4(),
            url="http://localhost:9200",
            api_key="secret-key",
            verify_tls=False,
        )

    decoded = json.loads(decrypt_secret(conn.access_token_enc))
    assert decoded["api_key"] == "secret-key"
    assert decoded["url"] == "http://localhost:9200"
    assert conn.external_login == "prism-es"
    assert "secret-key" not in (conn.external_login or "")


@pytest.mark.asyncio
async def test_bad_ping_does_not_upsert_connection() -> None:
    repo = MagicMock()
    repo.upsert_connection = AsyncMock()
    service = ElasticsearchService(repo)

    with patch.object(
        ElasticsearchService,
        "ping",
        AsyncMock(side_effect=ValidationError("Failed to reach Elasticsearch cluster")),
    ):
        with pytest.raises(ValidationError):
            await service.connect(
                user_id=uuid4(),
                url="http://localhost:9200",
                api_key="bad",
                verify_tls=True,
            )
    repo.upsert_connection.assert_not_called()


@pytest.mark.asyncio
async def test_list_indices_maps_cat_indices() -> None:
    repo = MagicMock()
    user_id = uuid4()
    conn = OAuthConnection(
        user_id=user_id,
        provider="elasticsearch",
        access_token_enc=encrypt_secret(
            json.dumps({"url": "http://es:9200", "api_key": "k", "verify_tls": False})
        ),
        is_active=True,
    )
    repo.get_by_provider = AsyncMock(return_value=conn)
    service = ElasticsearchService(repo)

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def get(self, url, params=None, headers=None):
            assert "_cat/indices" in url
            return _mock_response(
                200,
                [
                    {"index": ".kibana", "docs.count": "10", "store.size": "1kb", "health": "green"},
                    {
                        "index": "logs-app-prod",
                        "docs.count": "1200",
                        "store.size": "5mb",
                        "health": "yellow",
                    },
                ],
            )

    with patch("app.work.adapters.elasticsearch.service.httpx.AsyncClient", FakeClient):
        rows = await service.list_indices(user_id)

    assert len(rows) == 1
    assert rows[0]["name"] == "logs-app-prod"
    assert rows[0]["docs"] == 1200


@pytest.mark.asyncio
async def test_disconnect_deactivates_connection() -> None:
    repo = MagicMock()
    repo.deactivate = AsyncMock()
    service = ElasticsearchService(repo)
    user_id = uuid4()
    await service.disconnect(user_id)
    repo.deactivate.assert_awaited_once_with(user_id, "elasticsearch")


def test_normalizer_ecs_and_custom_docs() -> None:
    normalizer = ElasticsearchNormalizer()
    ecs = normalizer.normalize_hit(
        {
            "_index": "logs-app",
            "_id": "1",
            "_source": {
                "@timestamp": "2026-08-15T12:00:00Z",
                "message": "payment failed",
                "log": {"level": "error"},
                "service": {"name": "checkout"},
                "error": {
                    "type": "TimeoutError",
                    "stack_trace": 'File "app/pay.py", line 10',
                },
                "trace": {"id": "abc"},
            },
        }
    )
    assert ecs.provider == "elasticsearch"
    assert ecs.entity_type == WorkEntityType.LOG.value
    assert "TimeoutError" in (ecs.title or "")
    assert "checkout" in (ecs.title or "")
    assert "app/pay.py" in (ecs.body_raw or "")

    custom = normalizer.normalize_hit(
        {
            "_index": "app-logs",
            "_id": "2",
            "_source": {
                "time": "2026-08-15T13:00:00+00:00",
                "msg": "boom",
                "lvl": "ERROR",
                "app": "billing",
                "stack_trace": "at Foo.bar (src/foo.ts:12)",
            },
        }
    )
    assert "billing" in (custom.title or "")
    assert "boom" in (custom.body_raw or "")


def test_signature_clustering_caps_digests() -> None:
    normalizer = ElasticsearchNormalizer()
    entities = []
    for i in range(5):
        entities.append(
            normalizer.normalize_hit(
                {
                    "_index": "logs",
                    "_id": str(i),
                    "_source": {
                        "@timestamp": f"2026-08-15T12:0{i}:00Z",
                        "message": "TimeoutError on charge",
                        "log": {"level": "error"},
                        "service": {"name": "checkout"},
                        "error": {
                            "type": "TimeoutError",
                            "stack_trace": 'File "pay.py", line 1',
                        },
                    },
                }
            )
        )
    digests = cluster_hits_to_digests(entities, index_pattern="logs-*", cap=50)
    assert len(digests) == 1
    assert digests[0].external_id.startswith("es:sig:")
    assert digests[0].metadata_json["count"] == 5


def test_event_temporal_classification_and_plan() -> None:
    cls = classify_query("why did checkout fail in the logs yesterday")
    assert cls.query_class == QueryClass.EVENT_TEMPORAL
    plan = plan_retrieval("why did checkout fail in the logs yesterday")
    assert plan.run_event_resolver is True
    assert _time_range_gte("errors in the last hour") == "now-1h"
    assert _time_range_gte("spike yesterday") == "now-1d/d"
    assert _time_range_gte("why did update fail in the logs recently") == "now-7d"

    # Natural debug ask without the word "logs" still fans out via intent.needs_logs
    from app.intelligence.query_intent import plan_intent_heuristic

    debug_intent = plan_intent_heuristic(
        "why am I not able to delete a task",
        has_es_binding=True,
    )
    debug_plan = plan_retrieval("why am I not able to delete a task", intent=debug_intent)
    assert debug_intent.needs_logs is True
    assert debug_plan.run_event_resolver is True


@pytest.mark.asyncio
async def test_event_resolver_builds_capped_search_and_live_hits() -> None:
    session = MagicMock()
    project_id = uuid4()
    user_id = uuid4()
    binding = ProjectBinding(
        id=uuid4(),
        user_id=user_id,
        project_id=project_id,
        provider=WorkProvider.ELASTICSEARCH.value,
        external_workspace_id="es:9200",
        external_resource_id="logs-app-*",
        external_meta_json={"field_map": {}, "min_level": "error"},
        sync_status="ready",
        is_active=True,
    )

    resolver = EventResolver(session)
    resolver._bindings.get_for_project = AsyncMock(return_value=[binding])

    captured: dict = {}

    async def fake_search(self, uid, *, index_pattern, query_dsl, size=40):
        captured["index_pattern"] = index_pattern
        captured["query_dsl"] = query_dsl
        captured["size"] = size
        return [
            {
                "_index": "logs-app-prod",
                "_id": "99",
                "_source": {
                    "@timestamp": "2026-08-15T12:00:00Z",
                    "message": "checkout 500",
                    "log": {"level": "error"},
                    "service": {"name": "checkout"},
                    "error": {"type": "HTTPError"},
                },
            }
        ]

    with patch.object(ElasticsearchService, "search", fake_search):
        with patch.object(EventResolver, "_warm_digests", AsyncMock()):
            result = await resolver.resolve(
                project_id,
                user_id=user_id,
                query="checkout 500 last hour",
                warm_cache=False,
            )

    hits = result["hits"]
    assert result["status"] == "ok"
    assert result["hit_count"] == 1
    assert captured["index_pattern"] == "logs-app-*"
    assert captured["size"] == 40
    gte = captured["query_dsl"]["query"]["bool"]["filter"][0]["range"]["@timestamp"]["gte"]
    assert gte == "now-1h"
    assert len(hits) == 1
    assert hits[0]["kind"] == "log"
    assert hits[0]["source"] == "live"
    assert hits[0].get("stale_cache") is False
    # Binding min_level=error still applies level filter
    assert len(captured["query_dsl"]["query"]["bool"]["filter"]) >= 2


@pytest.mark.asyncio
async def test_event_resolver_falls_back_to_stale_cache() -> None:
    session = MagicMock()
    project_id = uuid4()
    user_id = uuid4()
    binding = ProjectBinding(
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
    entity = WorkEntity(
        id=uuid4(),
        project_id=project_id,
        binding_id=binding.id,
        entity_type=WorkEntityType.LOG.value,
        provider=WorkProvider.ELASTICSEARCH.value,
        external_id="es:sig:abcd",
        title="TimeoutError in checkout",
        body_raw="Count: 3\nSample: timeout",
        status="active",
        metadata_json={"is_signature_digest": True, "count": 3},
        source_updated_at=datetime.now(UTC),
    )

    resolver = EventResolver(session)
    resolver._bindings.get_for_project = AsyncMock(return_value=[binding])
    resolver._entities.list_for_project = AsyncMock(return_value=[entity])

    async def boom(*args, **kwargs):
        raise RuntimeError("cluster down")

    with patch.object(EventResolver, "_live_search", boom):
        result = await resolver.resolve(project_id, user_id=user_id, query="why errors in logs")

    hits = result["hits"]
    assert result["status"] == "stale_cache"
    assert len(hits) == 1
    assert hits[0]["stale_cache"] is True
    assert hits[0]["source"] == "stale_cache"
    assert "stale cache" in (hits[0].get("summary") or "").lower()


@pytest.mark.asyncio
async def test_assembler_prepends_event_resolver_hits(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.context.assembler import ContextAssembler
    from app.intelligence.services import QueryService

    query_service = MagicMock(spec=QueryService)
    query_service.search = AsyncMock(
        return_value=[
            {
                "hit_id": "code:1",
                "score": 0.5,
                "file_path": "a.py",
                "qualified_name": "a",
            }
        ]
    )
    query_service.pack_context = MagicMock(
        side_effect=lambda project_id, query, hits, **kwargs: {
            "symbols": hits[:8],
            "token_estimate": 100,
            "files": [],
        }
    )

    assembler = ContextAssembler(query_service=query_service, work_recall_factory=None)

    async def fake_resolve(self, project_id, *, user_id, query, warm_cache=True):
        return {
            "hits": [
                {
                    "hit_id": "log:es:1",
                    "kind": "log",
                    "score": 0.9,
                    "qualified_name": "TimeoutError",
                    "name": "es:1",
                    "file_path": "elasticsearch-log",
                    "chunk_text": "error body",
                    "source": "live",
                    "stale_cache": False,
                }
            ],
            "status": "ok",
            "hit_count": 1,
            "index_pattern": "logs-*",
            "time_gte": "now-1d/d",
            "query_terms": "checkout OR fail",
            "error": None,
        }

    monkeypatch.setattr(
        "app.work.recall.event_resolver.EventResolver.resolve",
        fake_resolve,
    )
    monkeypatch.setattr(
        "app.context.assembler.plan_retrieval",
        lambda q, **kwargs: plan_retrieval(
            "why did checkout fail in the logs yesterday",
            intent=kwargs.get("intent"),
        ),
    )
    monkeypatch.setattr(
        "app.context.assembler.plan_obligations_heuristic",
        lambda q: MagicMock(obligations=[], all_search_queries=lambda **k: []),
    )
    monkeypatch.setattr("app.context.assembler.expand_query_concepts", lambda q: q)
    monkeypatch.setattr(
        "app.context.assembler.score_pack_confidence",
        lambda *a, **k: (0.8, []),
    )
    monkeypatch.setattr("app.context.assembler.is_low_confidence", lambda *a, **k: False)
    monkeypatch.setattr("app.context.assembler.ground_obligations", lambda *a, **k: [])
    monkeypatch.setattr(
        "app.context.assembler.heuristic_answerability",
        lambda *a, **k: {"answerable": True, "coverage": 1.0},
    )

    async def fake_judge(self, *args, **kwargs):
        return {"answerable": True, "coverage": 1.0, "uncovered_obligations": []}

    monkeypatch.setattr(ContextAssembler, "_judge", fake_judge)
    monkeypatch.setattr(ContextAssembler, "_apply_coverage", lambda self, pack, answer: pack)

    from app.config import settings

    monkeypatch.setattr(settings, "retrieval_obligation_loop_enabled", False)
    monkeypatch.setattr(settings, "retrieval_answerability_enabled", False)

    result = await assembler.assemble(
        user_id=uuid4(),
        project_id=uuid4(),
        query="why did checkout fail in the logs yesterday",
        include_work=True,
        include_memory=False,
        db_session=MagicMock(),
        self_correct=False,
    )
    assert result.retrieval_trace.get("event_resolver_hits") == 1
    assert result.retrieval_trace.get("event_resolver_source") == "live"
    assert result.retrieval_trace.get("event_resolver", {}).get("status") == "ok"
    packed_hits = query_service.pack_context.call_args[0][2]
    assert packed_hits[0]["hit_id"] == "log:es:1"


def test_digests_from_raw_hits_roundtrip() -> None:
    hits = [
        {
            "_index": "logs",
            "_id": "a",
            "_source": {
                "@timestamp": "2026-08-15T10:00:00Z",
                "message": "null pointer",
                "log": {"level": "error"},
                "service": {"name": "api"},
                "error": {"type": "NullPointer", "stack_trace": 'File "main.py", line 3'},
            },
        },
        {
            "_index": "logs",
            "_id": "b",
            "_source": {
                "@timestamp": "2026-08-15T11:00:00Z",
                "message": "null pointer again",
                "log": {"level": "error"},
                "service": {"name": "api"},
                "error": {"type": "NullPointer", "stack_trace": 'File "main.py", line 3'},
            },
        },
    ]
    digests = digests_from_raw_hits(hits, field_map=None, index_pattern="logs-*", cap=10)
    assert len(digests) == 1
    assert digests[0].metadata_json["count"] == 2


def test_validate_url_rejects_non_http() -> None:
    service = ElasticsearchService(MagicMock())
    with pytest.raises(ValidationError):
        service.validate_url("ftp://evil")
    assert service.validate_url("https://es.example.com:9200/") == "https://es.example.com:9200"


def test_rewrite_localhost_in_docker(monkeypatch: pytest.MonkeyPatch) -> None:
    service = ElasticsearchService(MagicMock())
    monkeypatch.setenv("PRISM_IN_DOCKER", "true")
    assert (
        service.rewrite_url_for_runtime("http://localhost:9200")
        == "http://host.docker.internal:9200"
    )
    assert (
        service.rewrite_url_for_runtime("http://127.0.0.1:9200")
        == "http://host.docker.internal:9200"
    )
    assert service.rewrite_url_for_runtime("https://es.cloud:9243") == "https://es.cloud:9243"


def test_auth_headers_basic_and_empty() -> None:
    service = ElasticsearchService(MagicMock())
    assert "Authorization" not in service._auth_headers("")
    basic = service._auth_headers("basic:elastic:changeme")
    assert basic["Authorization"].startswith("Basic ")
    # Common local form without prefix
    elastic = service._auth_headers("elastic:changeme")
    assert elastic["Authorization"].startswith("Basic ")
    expected = base64.b64encode(b"elastic:changeme").decode("ascii")
    assert elastic["Authorization"] == f"Basic {expected}"
    api = service._auth_headers("abcd==")
    assert api["Authorization"] == "ApiKey abcd=="
    # Paste from curl examples
    encoded = "c1gzcUJxQUJ3RGJrY2ZJZ0FON0g6MjhVSkF5dUtUX2V0X3EyUl9PTURYZw=="
    from_curl = service._auth_headers(f"ApiKey {encoded}")
    assert from_curl["Authorization"] == f"ApiKey {encoded}"
    from_header = service._auth_headers(f'Authorization: ApiKey {encoded}')
    assert from_header["Authorization"] == f"ApiKey {encoded}"
    raw = service._auth_headers(encoded)
    assert raw["Authorization"] == f"ApiKey {encoded}"


@pytest.mark.asyncio
async def test_ping_maps_401_to_clear_validation_error(monkeypatch: pytest.MonkeyPatch) -> None:
    service = ElasticsearchService(MagicMock())
    monkeypatch.delenv("PRISM_IN_DOCKER", raising=False)

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def get(self, url, headers=None):
            return httpx.Response(
                401,
                json={"error": {"type": "security_exception"}},
                request=httpx.Request("GET", url),
            )

    with patch("app.work.adapters.elasticsearch.service.httpx.AsyncClient", FakeClient):
        with pytest.raises(ValidationError, match="rejected credentials"):
            await service.ping(url="http://es:9200", api_key="bad", verify_tls=False)


def test_query_terms_and_recent_window() -> None:
    terms = _query_terms("Can you tell me why update task failed in the logs recently")
    low = terms.lower()
    assert "can" not in low.split(" or ")
    assert "you" not in low.split(" or ")
    assert "update" in low
    assert "task" in low
    assert _time_range_gte("fail in logs recently") == "now-7d"
    # Thin debug ask gets error fallback
    thin = _query_terms("why fail")
    assert "error" in thin.lower()


def test_level_filter_not_forced_by_default_field_map() -> None:
    q = "why did update task fail in the logs recently"
    # fail alone without strong incident words → no level filter unless binding sets min_level
    assert _should_apply_level_filter(q, {}) is False
    assert _should_apply_level_filter(q, {"min_level": "error"}) is True
    assert _should_apply_level_filter("why exception in checkout", {}) is True


@pytest.mark.asyncio
async def test_resolve_no_binding_status() -> None:
    resolver = EventResolver(MagicMock())
    resolver._bindings.get_for_project = AsyncMock(return_value=[])
    result = await resolver.resolve(uuid4(), user_id=uuid4(), query="why errors in logs")
    assert result["status"] == "no_binding"
    assert result["hits"] == []
    assert result["hit_count"] == 0


@pytest.mark.asyncio
async def test_resolve_empty_search_status() -> None:
    session = MagicMock()
    project_id = uuid4()
    user_id = uuid4()
    binding = ProjectBinding(
        id=uuid4(),
        user_id=user_id,
        project_id=project_id,
        provider=WorkProvider.ELASTICSEARCH.value,
        external_workspace_id="es",
        external_resource_id="fastapi-todo-logs",
        external_meta_json={},
        sync_status="ready",
        is_active=True,
    )
    resolver = EventResolver(session)
    resolver._bindings.get_for_project = AsyncMock(return_value=[binding])

    async def empty_search(*args, **kwargs):
        return []

    with patch.object(EventResolver, "_live_search", empty_search):
        result = await resolver.resolve(
            project_id, user_id=user_id, query="why did update fail in the logs recently"
        )
    assert result["status"] == "empty_search"
    assert result["index_pattern"] == "fastapi-todo-logs"
    assert result["hit_count"] == 0


@pytest.mark.asyncio
async def test_resolve_live_failed_without_cache() -> None:
    session = MagicMock()
    project_id = uuid4()
    user_id = uuid4()
    binding = ProjectBinding(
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
    resolver = EventResolver(session)
    resolver._bindings.get_for_project = AsyncMock(return_value=[binding])
    resolver._entities.list_for_project = AsyncMock(return_value=[])

    async def boom(*args, **kwargs):
        raise RuntimeError("connection refused")

    with patch.object(EventResolver, "_live_search", boom):
        result = await resolver.resolve(project_id, user_id=user_id, query="errors in logs")
    assert result["status"] == "live_failed"
    assert "connection refused" in (result.get("error") or "")
    assert result["hits"] == []


@pytest.mark.asyncio
async def test_resolve_fail_query_skips_level_filter_without_binding_min_level() -> None:
    session = MagicMock()
    project_id = uuid4()
    user_id = uuid4()
    binding = ProjectBinding(
        id=uuid4(),
        user_id=user_id,
        project_id=project_id,
        provider=WorkProvider.ELASTICSEARCH.value,
        external_workspace_id="es",
        external_resource_id="fastapi-todo-logs",
        external_meta_json={},  # no min_level
        sync_status="ready",
        is_active=True,
    )
    resolver = EventResolver(session)
    resolver._bindings.get_for_project = AsyncMock(return_value=[binding])
    captured: dict = {}

    async def fake_search(self, uid, *, index_pattern, query_dsl, size=40):
        captured["query_dsl"] = query_dsl
        return [
            {
                "_index": "fastapi-todo-logs",
                "_id": "1",
                "_source": {
                    "@timestamp": "2026-08-15T12:00:00Z",
                    "message": "update task failed",
                    "log": {"level": "info"},
                },
            }
        ]

    with patch.object(ElasticsearchService, "search", fake_search):
        with patch.object(EventResolver, "_warm_digests", AsyncMock()):
            result = await resolver.resolve(
                project_id,
                user_id=user_id,
                query="why did update task fail in the logs recently",
                warm_cache=False,
            )
    assert result["status"] == "ok"
    filters = captured["query_dsl"]["query"]["bool"]["filter"]
    # Only time range filter — no level filter
    assert len(filters) == 1
    assert "range" in filters[0]


@pytest.mark.asyncio
async def test_assembler_warns_when_event_resolver_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.context.assembler import ContextAssembler
    from app.intelligence.services import QueryService

    query_service = MagicMock(spec=QueryService)
    query_service.search = AsyncMock(
        return_value=[
            {
                "hit_id": "code:1",
                "score": 0.5,
                "file_path": "a.py",
                "qualified_name": "a",
            }
        ]
    )
    query_service.pack_context = MagicMock(
        side_effect=lambda project_id, query, hits, **kwargs: {
            "symbols": hits[:8],
            "token_estimate": 100,
            "files": [],
            "warnings": [],
        }
    )
    assembler = ContextAssembler(query_service=query_service, work_recall_factory=None)

    async def fake_resolve(self, project_id, *, user_id, query, warm_cache=True):
        return {
            "hits": [],
            "status": "no_binding",
            "hit_count": 0,
            "index_pattern": None,
            "time_gte": "now-7d",
            "query_terms": "update OR task",
            "error": None,
        }

    monkeypatch.setattr(
        "app.work.recall.event_resolver.EventResolver.resolve",
        fake_resolve,
    )
    monkeypatch.setattr(
        "app.context.assembler.plan_retrieval",
        lambda q, **kwargs: plan_retrieval(
            "why did update task fail in the logs recently",
            intent=kwargs.get("intent"),
        ),
    )
    monkeypatch.setattr(
        "app.context.assembler.plan_obligations_heuristic",
        lambda q: MagicMock(obligations=[], all_search_queries=lambda **k: []),
    )
    monkeypatch.setattr("app.context.assembler.expand_query_concepts", lambda q: q)
    monkeypatch.setattr(
        "app.context.assembler.score_pack_confidence",
        lambda *a, **k: (0.8, []),
    )
    monkeypatch.setattr("app.context.assembler.is_low_confidence", lambda *a, **k: False)
    monkeypatch.setattr("app.context.assembler.ground_obligations", lambda *a, **k: [])
    monkeypatch.setattr(
        "app.context.assembler.heuristic_answerability",
        lambda *a, **k: {"answerable": True, "coverage": 1.0},
    )

    async def fake_judge(self, *args, **kwargs):
        return {"answerable": True, "coverage": 1.0, "uncovered_obligations": []}

    monkeypatch.setattr(ContextAssembler, "_judge", fake_judge)
    monkeypatch.setattr(ContextAssembler, "_apply_coverage", lambda self, pack, answer: pack)

    from app.config import settings

    monkeypatch.setattr(settings, "retrieval_obligation_loop_enabled", False)
    monkeypatch.setattr(settings, "retrieval_answerability_enabled", False)

    result = await assembler.assemble(
        user_id=uuid4(),
        project_id=uuid4(),
        query="why did update task fail in the logs recently",
        include_work=True,
        include_memory=False,
        db_session=MagicMock(),
        self_correct=False,
    )
    assert result.retrieval_trace.get("event_resolver", {}).get("status") == "no_binding"
    assert result.retrieval_trace.get("event_resolver_hits") == 0
    assert any("no_binding" in w for w in result.warnings)
    ctx = result.to_retrieved_context()
    assert any("no_binding" in w for w in (ctx.get("warnings") or []))
