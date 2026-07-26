"""Executable architecture golden suite — recall@k on fixture source."""

from __future__ import annotations

import json
from pathlib import Path
from uuid import uuid4

import pytest

from app.context.concept_expand import expand_query_concepts
from app.intelligence.chunks import build_chunks_for_symbols
from app.intelligence.dependencies import init_intelligence_store
from app.intelligence.parser import TreeSitterParser
from app.intelligence.repository import IntelligenceRepository
from app.intelligence.services import IngestService, QueryService

SUITE_DIR = (
    Path(__file__).resolve().parents[1]
    / "app"
    / "intelligence"
    / "eval"
    / "suites"
    / "architecture_goldens"
)
SRC_DIR = SUITE_DIR / "src"
CASES_PATH = SUITE_DIR / "cases.json"


def test_architecture_golden_suite_loads():
    payload = json.loads(CASES_PATH.read_text(encoding="utf-8"))
    cases = payload["cases"]
    assert len(cases) >= 4
    assert any(c["id"] == "action-scope-map" for c in cases)


def test_gating_query_expands_for_goldens():
    expanded = expand_query_concepts("What is the layer thats being used gating?")
    assert "enforcement" in expanded.lower() or "policy" in expanded.lower()


@pytest.mark.asyncio
async def test_architecture_goldens_recall(tmp_path: Path):
    if not SRC_DIR.exists():
        pytest.skip("architecture golden fixture src missing")

    db_path = tmp_path / "intel.db"
    store = init_intelligence_store(db_path)
    repo = IntelligenceRepository(store)
    ingest = IngestService(repo)
    query = QueryService(repo)
    project_id = uuid4()
    pid = str(project_id)
    repo.ensure_project(pid)

    parser = TreeSitterParser()
    files: list[dict] = []
    symbols: list[dict] = []
    file_sources: dict[str, str] = {}
    for path in SRC_DIR.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(SRC_DIR).as_posix()
        text = path.read_text(encoding="utf-8")
        file_sources[rel] = text
        lang = "python" if rel.endswith(".py") else "javascript" if rel.endswith(".js") else None
        if not lang:
            continue
        files.append(
            {
                "path": rel,
                "language": lang,
                "content_hash": "x",
                "file_class": "production" if "/test" not in rel and "/example" not in rel else "test",
                "source_stream": "fixture",
            }
        )
        parsed = parser.parse_file(rel, lang, text)
        for sym in parsed.symbols:
            symbols.append(
                {
                    "symbol_id": f"{rel}:{sym.qualified_name}:{sym.start_line}",
                    "file_path": rel,
                    "kind": sym.kind,
                    "name": sym.name,
                    "qualified_name": sym.qualified_name,
                    "start_line": sym.start_line,
                    "end_line": sym.end_line,
                    "signature": sym.signature,
                    "docstring": sym.docstring,
                    "body_snippet": sym.body_snippet,
                    "signature_hash": sym.signature_hash,
                }
            )

    assert any(s["name"] == "ACTION_SCOPE_MAP" for s in symbols), "constant map must be indexed"

    chunks = build_chunks_for_symbols(
        project_id=pid,
        symbols=symbols,
        language_by_path={f["path"]: f["language"] for f in files},
        file_sources=file_sources,
    )
    assert any(c["kind"] == "source_residual" or "ACTION_SCOPE_MAP" in (c.get("text") or "") for c in chunks)

    ingest.apply_structural_batch(
        project_id=project_id,
        batch_seq=1,
        merkle_root="fixture",
        index_generation=1,
        status="ready_structural",
        deleted_paths=[],
        deleted_symbol_ids=[],
        renames=[],
        files=files,
        symbols=symbols,
        edges=[],
        chunks=chunks,
        file_sources=file_sources,
        replace_snapshot=True,
    )

    cases = json.loads(CASES_PATH.read_text(encoding="utf-8"))["cases"]
    for case in cases:
        hits = await query.search(project_id, case["query"], limit=case.get("k") or 12)
        paths = [str(h.get("file_path") or "") for h in hits]
        # Also treat symbol names / chunk text as path-like evidence for ACTION_SCOPE_MAP token.
        blob = "\n".join(
            " ".join(
                str(h.get(k) or "")
                for k in ("file_path", "qualified_name", "name", "chunk_text", "body_snippet")
            )
            for h in hits
        )
        expected = case.get("expected_paths") or []
        matched = 0
        for exp in expected:
            if any(exp.lower() in p.lower() for p in paths) or exp.lower() in blob.lower():
                matched += 1
        recall = matched / max(1, len(expected))
        assert recall >= 0.5, (
            f"case {case['id']} recall={recall:.2f} expected={expected} got_paths={paths[:8]}"
        )

        if case["id"] == "action-scope-map":
            assert "ACTION_SCOPE_MAP" in blob or any("policy.py" in p or "policy.js" in p for p in paths), (
                "action-scope-map must surface policy mapping evidence"
            )
            # Examples alone are not enough.
            only_examples = paths and all("/example" in p or "email_agent" in p for p in paths[:3])
            assert not only_examples, "top hits must not be only examples"
