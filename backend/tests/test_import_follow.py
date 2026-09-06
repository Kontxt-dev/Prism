"""Question-complete hops: import follow, composition analog, shared-state keys."""

from __future__ import annotations

from uuid import uuid4

import pytest

from app.context.assembler import ContextAssembler
from app.intelligence.file_listing import build_listing
from app.intelligence.file_reader import FileReadResult, SymbolEntry
from app.intelligence.question_hops import (
    alias_stem,
    composition_score,
    composition_threshold,
    extract_import_specs,
    extract_shared_state_keys,
    inbound_search_terms,
    match_stem_paths,
    resolve_relative_candidates,
    split_query_conjuncts,
)
from app.intelligence.subject_grounding import distinctive_tokens


def _content(path: str, text: str, *, symbols=None) -> FileReadResult:
    lines = [(i + 1, line) for i, line in enumerate(text.splitlines() or [""])]
    return FileReadResult(
        kind="content",
        path=path,
        start_line=1,
        end_line=len(lines),
        lines=lines,
        symbols=list(symbols or []),
    )


class FakeQuery:
    def __init__(self, files: list[str], search_map: dict[str, list[dict]]):
        self.files = files
        self.search_map = search_map

    async def search(self, project_id, query, **kwargs):
        return list(self.search_map.get(query, []))

    def list_project_files(self, project_id, *, path=None, pattern=None, overlay_project_id=None):
        return build_listing(self.files, path=path, pattern=pattern)


class HopAssembler(ContextAssembler):
    def __init__(self, bodies: dict[str, FileReadResult], files: list[str], search_map=None):
        self._query = FakeQuery(files, search_map or {})  # type: ignore[assignment]
        self._memory = None
        self._work_recall_factory = None
        self._bodies = bodies
        self.reads: list[str] = []

    def read_file(self, project_id, *, path, symbol=None, start_line=None, end_line=None, overlay_project_id=None):
        self.reads.append(path)
        if path in self._bodies:
            return self._bodies[path]
        return FileReadResult(kind="not_found", path=path)


def test_relative_spec_resolves_suffixes():
    cands = resolve_relative_candidates("src/table/Table.tsx", "./useXData")
    assert any(c.endswith("useXData.ts") for c in cands)
    assert any(c.endswith("useXData.tsx") for c in cands)


def test_extract_relative_and_alias_specs():
    body = (
        "import { useXData } from './useXData'\n"
        "import { useDate } from '~/contexts/DateContext'\n"
    )
    specs = extract_import_specs(body)
    rel = [s for s in specs if s[2]]
    alias = [s for s in specs if not s[2]]
    assert rel and rel[0][0] == "./useXData"
    assert "useXData" in rel[0][1]
    assert alias and alias[0][0] == "~/contexts/DateContext"
    assert alias_stem(alias[0][0]) == "DateContext"


def test_unique_stem_vs_ambiguous():
    unique = match_stem_paths(
        ["src/contexts/DateContext.tsx", "src/hooks/useDate.ts"],
        "DateContext",
    )
    assert unique == ["src/contexts/DateContext.tsx"]
    ambiguous = match_stem_paths(
        ["a/DateContext.tsx", "b/DateContext.ts"],
        "DateContext",
    )
    assert len(ambiguous) == 2


def test_inbound_terms_use_stem_and_symbols():
    terms = inbound_search_terms(
        "src/hooks/use-keyword-filter.tsx",
        [SymbolEntry(name="useKeywordFilters", kind="function", start_line=1, end_line=10)],
    )
    assert "use-keyword-filter" in terms or "useKeywordFilters" in terms


def test_conjunct_split_and_composition_prefers_wired_file():
    query = (
        "Let users save named filter presets "
        "(date range + keyword contains/excludes + column set) on campaign tables"
    )
    conjuncts = split_query_conjuncts(query)
    assert len(conjuncts) >= 3
    date_only = {
        "file_path": "src/ui/DateRangePicker.tsx",
        "chunk_text": "export type Preset = { label: string }\nconst range = last7Days()\n",
    }
    wired = {
        "file_path": "src/ads/CampaignTable.tsx",
        "chunk_text": (
            "import { useDate } from '~/contexts/DateContext'\n"
            "import useKeywordFilters from '~/hooks/use-keyword-filter'\n"
            "import useColumnManagement from '~/hooks/use-column-management'\n"
            "export function CampaignTable() { return campaignContains }\n"
        ),
    }
    assert composition_score(wired, conjuncts) > composition_score(date_only, conjuncts)
    assert composition_score(date_only, conjuncts) < composition_threshold(len(conjuncts))


def test_shared_state_keys_from_storage_call():
    body = 'localStorage.getItem("my-key")\ncache.set("other", 1)\n'
    keys = extract_shared_state_keys(body)
    assert "my-key" in keys


@pytest.mark.asyncio
async def test_relative_import_follow_reads_sibling():
    table = (
        "import { useXData } from './useXData'\n"
        "export function Table() { return null }\n"
    )
    data = "export function useXData() { return ['ads-key'] }\n"
    asm = HopAssembler(
        {
            "src/table/Table.tsx": _content("src/table/Table.tsx", table),
            "src/table/useXData.ts": _content("src/table/useXData.ts", data),
        },
        ["src/table/Table.tsx", "src/table/useXData.ts"],
        {},
    )
    hits = [
        {
            "file_path": "src/table/Table.tsx",
            "code": table,
            "chunk_text": table,
            "match_channels": ["read_file"],
            "kind": "file_read",
        }
    ]
    merged, follow, pending = await asm._follow_question_hops(
        uuid4(), hits, ["src/table/Table.tsx"], query="how do query keys sync"
    )
    assert any(p.endswith("useXData.ts") for p in follow)
    assert any("useXData" in str(h.get("file_path") or "") for h in merged)


@pytest.mark.asyncio
async def test_inbound_then_relative_reaches_data_hook():
    hook = "const useKeywordFilters = () => {}\nexport default useKeywordFilters\n"
    table = (
        "import useKeywordFilters from '~/hooks/use-keyword-filter'\n"
        "import { useFBAdsCreativeData } from './useFBAdsCreativeData'\n"
        "export function Table() { useKeywordFilters() }\n"
    )
    data = "export function useFBAdsCreativeData() { return { queryKey: ['fb'] } }\n"
    hook_path = "src/hooks/use-keyword-filter.tsx"
    table_path = "src/table/Table.tsx"
    data_path = "src/table/useFBAdsCreativeData.ts"
    asm = HopAssembler(
        {
            hook_path: _content(
                hook_path,
                hook,
                symbols=[
                    SymbolEntry(
                        name="useKeywordFilters",
                        kind="function",
                        start_line=1,
                        end_line=2,
                    )
                ],
            ),
            table_path: _content(table_path, table),
            data_path: _content(data_path, data),
        },
        [hook_path, table_path, data_path],
        {
            "useKeywordFilters": [
                {
                    "file_path": table_path,
                    "chunk_text": table,
                    "kind": "function",
                    "score": 0.5,
                }
            ],
            "use-keyword-filter": [
                {
                    "file_path": table_path,
                    "chunk_text": table,
                    "kind": "function",
                    "score": 0.5,
                }
            ],
        },
    )
    hits = [
        {
            "file_path": hook_path,
            "code": hook,
            "chunk_text": hook,
            "match_channels": ["read_file"],
            "kind": "file_read",
            "_hop_symbols": [
                SymbolEntry(
                    name="useKeywordFilters",
                    kind="function",
                    start_line=1,
                    end_line=2,
                )
            ],
        }
    ]
    merged, follow, _pending = await asm._follow_question_hops(
        uuid4(), hits, [hook_path], query="keep contains excludes in sync with query keys"
    )
    assert table_path in follow
    assert data_path in follow
    paths = {str(h.get("file_path") or "") for h in merged}
    assert table_path in paths
    assert data_path in paths


@pytest.mark.asyncio
async def test_alias_unique_stem_reads_and_ambiguous_stays_pending():
    owner = (
        "import { useDate } from '~/contexts/DateContext'\n"
        "export function Page() { return null }\n"
    )
    ctx = "export function useDate() { return null }\n"
    owner_path = "src/ads/Page.tsx"
    ctx_path = "src/contexts/DateContext.tsx"
    asm = HopAssembler(
        {
            owner_path: _content(owner_path, owner),
            ctx_path: _content(ctx_path, ctx),
        },
        [owner_path, ctx_path],
        {},
    )
    hits = [
        {
            "file_path": owner_path,
            "code": owner,
            "chunk_text": owner,
            "match_channels": ["read_file"],
            "kind": "file_read",
        }
    ]
    _merged, follow, pending = await asm._follow_question_hops(
        uuid4(), hits, [owner_path], query="date range on campaign tables"
    )
    assert ctx_path in follow
    assert not any("DateContext" in p and p != ctx_path for p in follow)

    dup = HopAssembler(
        {
            owner_path: _content(owner_path, owner),
            ctx_path: _content(ctx_path, ctx),
            "src/other/DateContext.ts": _content(
                "src/other/DateContext.ts", "export const DateContext = 1\n"
            ),
        },
        [owner_path, ctx_path, "src/other/DateContext.ts"],
        {},
    )
    _m, follow2, pending2 = await dup._follow_question_hops(
        uuid4(), hits, [owner_path], query="date range"
    )
    assert ctx_path not in follow2 or len(match_stem_paths(dup._query.files, "DateContext")) != 1
    assert any("DateContext" in p for p in pending2)


def test_auto_read_prefers_composition_analog():
    query = "add date range + keyword filters + column set on campaign tables"
    date_only = {
        "file_path": "src/ui/DateRangePicker.tsx",
        "kind": "function",
        "name": "DateRangePicker",
        "chunk_text": "export type Preset = { label: string }\nfunction last7Days() { return date range }",
        "match_channels": ["scaffold_analog"],
    }
    wired = {
        "file_path": "src/ads/CampaignTable.tsx",
        "kind": "function",
        "name": "CampaignTable",
        "chunk_text": (
            "import { useDate } from '~/contexts/DateContext'\n"
            "import useKeywordFilters from '~/hooks/use-keyword-filter'\n"
            "import useColumnManagement from '~/hooks/use-column-management'\n"
        ),
        "match_channels": ["scaffold_analog"],
    }
    conjuncts = split_query_conjuncts(query)
    assert composition_score(wired, conjuncts) > composition_score(date_only, conjuncts)
    asm = HopAssembler(
        {
            "src/ui/DateRangePicker.tsx": _content(
                "src/ui/DateRangePicker.tsx", date_only["chunk_text"]
            ),
            "src/ads/CampaignTable.tsx": _content(
                "src/ads/CampaignTable.tsx", wired["chunk_text"]
            ),
        },
        ["src/ui/DateRangePicker.tsx", "src/ads/CampaignTable.tsx"],
        {},
    )
    _merged, paths = asm._auto_read_top_spans(uuid4(), [date_only, wired], query=query)
    assert paths[0] == "src/ads/CampaignTable.tsx"
    assert distinctive_tokens("date range")  # content-word fallback still works
