"""Immutable artifact caches keyed by project/snapshot/query."""

from __future__ import annotations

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
