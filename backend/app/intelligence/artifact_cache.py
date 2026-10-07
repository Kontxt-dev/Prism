"""Immutable artifact caches keyed by project/snapshot/query."""

from __future__ import annotations

import time
from collections import OrderedDict
from typing import Any


class LRUCache:
    def __init__(self, maxsize: int = 256) -> None:
        self._maxsize = max(1, maxsize)
        self._data: OrderedDict[str, Any] = OrderedDict()

    def get(self, key: str) -> Any | None:
        if key not in self._data:
            return None
        self._data.move_to_end(key)
        return self._data[key]

    def set(self, key: str, value: Any) -> None:
        if key in self._data:
            self._data.move_to_end(key)
        self._data[key] = value
        while len(self._data) > self._maxsize:
            self._data.popitem(last=False)


# Graph adjacency and repo-map artifacts for a published generation.
_GRAPH_ADJ: LRUCache = LRUCache(128)
_REPO_MAP: LRUCache = LRUCache(64)
_LITERAL: LRUCache = LRUCache(512)


def graph_adjacency_key(project_id: str, generation: int | str) -> str:
    return f"{project_id}:{generation}"


def get_graph_adjacency(project_id: str, generation: int | str) -> Any | None:
    return _GRAPH_ADJ.get(graph_adjacency_key(project_id, generation))


def set_graph_adjacency(project_id: str, generation: int | str, value: Any) -> None:
    _GRAPH_ADJ.set(graph_adjacency_key(project_id, generation), value)


def get_repo_map_cache(project_id: str, generation: int | str) -> Any | None:
    return _REPO_MAP.get(graph_adjacency_key(project_id, generation))


def set_repo_map_cache(project_id: str, generation: int | str, value: Any) -> None:
    _REPO_MAP.set(graph_adjacency_key(project_id, generation), value)


def get_literal_cache(key: str) -> Any | None:
    return _LITERAL.get(key)


def set_literal_cache(key: str, value: Any) -> None:
    _LITERAL.set(key, value)


# Short-TTL cache for full assembled-context results, for callers that repeat
# near-identical queries in quick succession (e.g. a hook re-issuing the same
# fixed onboarding query every session). Opt-in per caller — see
# GPTIntegrationService.get_context's cache_ttl_seconds param.
_CONTEXT_RESULT: LRUCache = LRUCache(256)


def context_result_key(
    project_id: str,
    index_generation: int | str,
    query: str,
    limit: int,
    *,
    include_memory: bool = True,
    include_work: bool = True,
) -> str:
    # index_generation makes a cache entry unreachable the moment the project
    # reindexes, so a long TTL is safe here -- correctness rides on the key,
    # not the clock. Whichever caller hits an uncached (project, generation,
    # query) combination first pays the full retrieval cost once; everyone
    # else within the same generation gets the cached result.
    return f"{project_id}:{index_generation}:{limit}:{include_memory}:{include_work}:{query.strip().lower()}"


def get_cached_context_result(key: str, ttl_seconds: float) -> Any | None:
    entry = _CONTEXT_RESULT.get(key)
    if entry is None:
        return None
    cached_at, value = entry
    if (time.monotonic() - cached_at) > ttl_seconds:
        return None
    return value


def set_cached_context_result(key: str, value: Any) -> None:
    _CONTEXT_RESULT.set(key, (time.monotonic(), value))
