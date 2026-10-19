"""HTTP-aware error digests: cold/warm store diversity + plan-aware recall."""

from __future__ import annotations

from datetime import UTC, datetime

from app.core.enums import WorkEntityType
from app.work.adapters.base import NormalizedWorkEntity
from app.work.adapters.splunk.signatures import digests_from_raw_results
from app.work.observability.error_digest import (
    digests_cover_plan,
    extract_http_ops,
    http_methods_from_query,
    rank_hits_for_plan,
    select_digests_for_store,
)
from app.work.observability.live_policy import prefer_memory
from app.work.recall.log_query import build_log_query_plan


def test_extract_access_line() -> None:
    ops = extract_http_ops(
        message='DELETE /api/tasks/1 -> 500 in 2ms (Unhandled Exception: NoneType)'
    )
    assert ops["http_method"] == "DELETE"
    assert ops["route"] == "/api/tasks/1"
    assert ops["status_code"] == "500"


def test_outcome_phrasing_maps_to_http_method() -> None:
    assert http_methods_from_query(
        "Task was not deleted when I called DELETE method on /api/tasks/{task_id}."
    ) == ["DELETE"]
    assert "PUT" in http_methods_from_query("I am not able to update a task")


def test_search_terms_ands_method() -> None:
    plan = build_log_query_plan(
        "Task was not deleted when I called DELETE method on /api/tasks/1. Can you check?"
    )
    assert plan.http_methods == ["DELETE"]
    q = plan.search_terms()
    assert "DELETE" in q
    assert " AND " in q
    # Must not be a flat OR that lets PUT win via "task"
    assert not q.upper().startswith("DELETE OR")


def test_cold_digest_keeps_delete_alongside_put() -> None:
    """High-volume PUT samples must not erase DELETE signatures at store cap."""
    rows = []
    for i in range(30):
        rows.append(
            {
                "_time": "2026-10-18T17:00:00Z",
                "_raw": f"PUT /api/tasks/{i % 3} -> 500 (Unhandled Exception: 'change_log')",
                "log_level": "error",
                "sourcetype": "tasks_api",
            }
        )
    rows.append(
        {
            "_time": "2026-10-18T17:39:35Z",
            "_raw": (
                "DELETE /api/tasks/1 -> 500 Internal Server Error\n"
                "TypeError: 'NoneType' object is not subscriptable"
            ),
            "log_level": "error",
            "sourcetype": "tasks_api",
        }
    )
    digests = digests_from_raw_results(rows, index="main", cap=8)
    methods = {(d.metadata_json or {}).get("http_method") for d in digests}
    assert "DELETE" in methods
    assert "PUT" in methods
    delete = next(d for d in digests if (d.metadata_json or {}).get("http_method") == "DELETE")
    assert "/api/tasks" in str((delete.metadata_json or {}).get("route") or "")


def test_rank_hits_prefers_delete_over_put_noise() -> None:
    plan = build_log_query_plan("why was DELETE /api/tasks failing")
    hits = [
        {
            "summary": "PUT /api/tasks/1 change_log",
            "metadata": {
                "http_method": "PUT",
                "route": "/api/tasks/1",
                "count": 99,
                "message": "PUT /api/tasks/1 -> 500 change_log",
            },
            "score": 0.9,
        },
        {
            "summary": "DELETE /api/tasks/1 NoneType",
            "metadata": {
                "http_method": "DELETE",
                "route": "/api/tasks/1",
                "count": 2,
                "message": "DELETE /api/tasks/1 -> 500 NoneType",
            },
            "score": 0.5,
        },
    ]
    ranked = rank_hits_for_plan(hits, plan)
    assert ranked[0]["metadata"]["http_method"] == "DELETE"


def test_prefer_memory_skipped_when_digests_are_hollow() -> None:
    plan = build_log_query_plan("why are there errors")
    hollow = [
        {
            "kind": "log",
            "file_path": "elasticsearch-log-cache",
            "qualified_name": "log event",
            "source": "memory",
            "chunk_text": "Level: ERROR\nService: unknown\nSample 1: log event",
            "metadata": {
                "level": "ERROR",
                "service": "unknown",
                "message": "log event",
                "last_seen": datetime.now(UTC).isoformat(),
                "count": 5,
            },
        }
    ] * 3
    assert (
        prefer_memory(plan, conclusions=[], digest_hits=hollow, query="why are there errors")
        is False
    )


def test_prefer_memory_skipped_when_digests_miss_method() -> None:
    plan = build_log_query_plan("Task was not deleted on DELETE /api/tasks/1")
    put_only = [
        {
            "metadata": {
                "count": 10,
                "last_seen": datetime.now(UTC).isoformat(),
                "http_method": "PUT",
                "message": "PUT /api/tasks/1 -> 500 change_log",
            }
        }
    ] * 3
    assert digests_cover_plan(put_only, plan) is False
    assert (
        prefer_memory(
            plan,
            conclusions=[],
            digest_hits=put_only,
            query="Task was not deleted on DELETE /api/tasks/1",
        )
        is False
    )


def test_select_digests_round_robin_methods() -> None:
    def _d(method: str, n: int) -> NormalizedWorkEntity:
        return NormalizedWorkEntity(
            entity_type=WorkEntityType.LOG.value,
            provider="splunk",
            external_id=f"sig-{method}-{n}",
            title=f"{method} err",
            body_raw="",
            status="active",
            external_url=None,
            metadata_json={"http_method": method, "count": 100 - n},
            source_updated_at=datetime.now(UTC),
        )

    digests = [_d("PUT", i) for i in range(10)] + [_d("DELETE", 0)]
    picked = select_digests_for_store(digests, cap=4)
    methods = {(d.metadata_json or {}).get("http_method") for d in picked}
    assert "DELETE" in methods
