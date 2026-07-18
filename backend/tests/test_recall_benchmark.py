"""Golden-file recall@k benchmarks for Phase D retrieval quality."""

from __future__ import annotations

import json
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from app.intelligence.chunks import build_chunks_for_symbols
from app.intelligence.query_classify import QueryClass, classify_query
from app.intelligence.recall_metrics import mean_reciprocal_rank, precision_at_k, recall_at_k
from app.intelligence.repository import IntelligenceRepository
from app.intelligence.services import QueryService, ScanService
from app.intelligence.store import IntelligenceStore

FIXTURE_ROOT = Path(__file__).resolve().parent / "fixtures" / "recall_golden"
QUERIES_PATH = FIXTURE_ROOT / "queries.json"

# Raised Phase D soft gates (lexical multi-channel; dense optional offline)
MIN_PRECISION_AT_5 = 0.45
MIN_RECALL_AT_5 = 0.65
MIN_MRR = 0.55
MIN_FILE_RECALL_AT_5 = 0.75


def _load_queries() -> list[dict]:
    return json.loads(QUERIES_PATH.read_text(encoding="utf-8"))


def _index_fixture(tmp_path: Path) -> tuple[str, IntelligenceRepository]:
    store = IntelligenceStore(tmp_path / "recall.db")
    repo = IntelligenceRepository(store)
    project_id = str(uuid4())
    repo.ensure_project(project_id)

    payload = ScanService().build_index_payload(
        project_id=project_id,
        root_path=str(FIXTURE_ROOT / "src"),
    )
    chunks = build_chunks_for_symbols(
        project_id=project_id,
        symbols=payload["symbols"],
        language_by_path={f["path"]: f.get("language") for f in payload["files"]},
    )
    repo.apply_batch(
        project_id=project_id,
        batch_seq=1,
        merkle_root=payload["merkle_root"],
        index_generation=1,
        status="ready_structural",
        deleted_paths=[],
        deleted_symbol_ids=[],
        renames=[],
        files=payload["files"],
        symbols=payload["symbols"],
        edges=payload["edges"],
        chunks=chunks,
    )
    return project_id, repo


def test_recall_metrics_helpers():
    retrieved = ["UserService.login", "other", "login"]
    expected = ["login", "UserService"]
    assert precision_at_k(retrieved, expected, 3) == pytest.approx(2 / 3)
    assert recall_at_k(retrieved, expected, 3) == 1.0
    assert mean_reciprocal_rank(retrieved, expected) == 1.0

    partial = ["UserService.login", "other", "baz"]
    partial_expected = ["login", "logout"]
    assert recall_at_k(partial, partial_expected, 3) == 0.5


def test_golden_fixture_indexes_symbols(tmp_path: Path):
    project_id, repo = _index_fixture(tmp_path)
    symbols = repo.list_active_symbols(project_id)
    names = {s["qualified_name"] for s in symbols}
    assert "UserService.login" in names
    assert "retry_payment" in names
    assert "User.authenticate" in names
    assert repo.list_active_code_chunks(project_id)


def test_golden_lexical_recall_benchmark(tmp_path: Path):
    project_id, repo = _index_fixture(tmp_path)
    queries = _load_queries()

    precisions: list[float] = []
    recalls: list[float] = []
    mrrs: list[float] = []

    for item in queries:
        k = int(item.get("k", 5))
        hits = repo.search_fts(project_id, item["query"], limit=k)
        retrieved = [row["qualified_name"] for row in hits]
        expected = item["expected_qualified_names"]
        precisions.append(precision_at_k(retrieved, expected, k))
        recalls.append(recall_at_k(retrieved, expected, k))
        mrrs.append(mean_reciprocal_rank(retrieved, expected))

    avg_precision = sum(precisions) / len(precisions)
    avg_recall = sum(recalls) / len(recalls)
    avg_mrr = sum(mrrs) / len(mrrs)

    assert avg_precision >= 0.40, f"precision@k {avg_precision:.2f} below 0.40"
    assert avg_recall >= 0.50, f"recall@k {avg_recall:.2f} below 0.50"
    assert avg_mrr >= 0.40, f"MRR {avg_mrr:.2f} below 0.40"


@pytest.mark.asyncio
async def test_golden_multichannel_recall_benchmark(tmp_path: Path):
    project_id, repo = _index_fixture(tmp_path)
    service = QueryService(repo)
    queries = _load_queries()

    precisions: list[float] = []
    recalls: list[float] = []
    mrrs: list[float] = []
    file_recalls: list[float] = []

    for item in queries:
        k = int(item.get("k", 5))
        hits = await service.search(UUID(project_id), item["query"], limit=k, mode="lexical")
        retrieved = [row["qualified_name"] for row in hits]
        expected = item["expected_qualified_names"]
        precisions.append(precision_at_k(retrieved, expected, k))
        recalls.append(recall_at_k(retrieved, expected, k))
        mrrs.append(mean_reciprocal_rank(retrieved, expected))

        expected_files = item.get("expected_paths") or []
        if expected_files:
            retrieved_paths = [row["file_path"] for row in hits]
            file_recalls.append(recall_at_k(retrieved_paths, expected_files, k))

    avg_precision = sum(precisions) / len(precisions)
    avg_recall = sum(recalls) / len(recalls)
    avg_mrr = sum(mrrs) / len(mrrs)

    assert avg_precision >= MIN_PRECISION_AT_5, (
        f"precision@k {avg_precision:.2f} below {MIN_PRECISION_AT_5}"
    )
    assert avg_recall >= MIN_RECALL_AT_5, f"recall@k {avg_recall:.2f} below {MIN_RECALL_AT_5}"
    assert avg_mrr >= MIN_MRR, f"MRR {avg_mrr:.2f} below {MIN_MRR}"
    if file_recalls:
        avg_file_recall = sum(file_recalls) / len(file_recalls)
        assert avg_file_recall >= MIN_FILE_RECALL_AT_5, (
            f"file recall@k {avg_file_recall:.2f} below {MIN_FILE_RECALL_AT_5}"
        )


def test_cross_file_call_resolution_in_fixture(tmp_path: Path):
    project_id, repo = _index_fixture(tmp_path)
    edges = repo.list_active_edges(project_id)
    resolved_calls = [
        e for e in edges if e.get("edge_type") == "calls" and e.get("to_symbol_id") is not None
    ]
    assert resolved_calls


def test_query_classification_kinds():
    assert classify_query('File "app/service.py", line 12, in login').query_class == QueryClass.STACK_TRACE
    assert classify_query("UserService.login").query_class == QueryClass.IDENTIFIER
    assert classify_query("how does payment retry work").query_class == QueryClass.FEATURE
    assert classify_query("docker compose env config").query_class == QueryClass.CONFIG
    assert classify_query("module dependency architecture").query_class == QueryClass.ARCHITECTURE
