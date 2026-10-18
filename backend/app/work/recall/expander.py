from __future__ import annotations



import re

from typing import Any



from sqlalchemy.ext.asyncio import AsyncSession



from app.core.enums import EdgeType

from app.db.models.work_entity import WorkEntity

from app.intelligence.dependencies import get_intelligence_repository

from app.intelligence.test_paths import is_test_file

from app.repositories.work_repository import (

    ContextRelationRepository,

    EntityTimelineRepository,

    WorkEntityRepository,

    WorkRelationRepository,

)



_TEST_PATH_RE = re.compile(

    r"(^|/)(tests?|__tests__|spec|__specs__)(/|$)|_test\.|_spec\.|\.test\.|\.spec\.",

    re.IGNORECASE,

)





class ContextExpander:

    def __init__(self, session: AsyncSession) -> None:

        self._session = session

        self._entities = WorkEntityRepository(session)

        self._work_relations = WorkRelationRepository(session)

        self._context_relations = ContextRelationRepository(session)

        self._timeline = EntityTimelineRepository(session)

        self._intelligence = get_intelligence_repository()



    async def expand_work(self, entity: WorkEntity) -> dict[str, Any]:

        neighbors = await self._work_relations.list_neighbors(entity.id)

        related_entities: list[WorkEntity] = []

        for rel in neighbors:

            other_id = rel.to_entity_id if rel.from_entity_id == entity.id else rel.from_entity_id

            other = await self._entities.get_by_id(other_id)

            if other and other.tombstoned_at is None:

                related_entities.append(other)



        comments = [e for e in related_entities if e.entity_type == "comment"]

        epics = [e for e in related_entities if e.entity_type == "epic"]

        related_docs = [
            e
            for e in related_entities
            if e.provider != entity.provider and e.entity_type in {"document", "work_item"}
        ]

        related_logs = [e for e in related_entities if e.entity_type == "log"][:8]

        siblings = await self._entities.list_for_project(entity.project_id, limit=30)

        sibling_items = [

            s

            for s in siblings

            if s.id != entity.id

            and s.entity_type == "work_item"

            and (s.metadata_json or {}).get("parent_key")

            == (entity.metadata_json or {}).get("parent_key")

        ][:8]



        timeline = await self._timeline.list_for_entity(entity.id, limit=20)

        return {

            "entity": entity,

            "comments": comments,

            "epics": epics,

            "related_docs": related_docs,

            "related_logs": related_logs,

            "siblings": sibling_items,

            "timeline": timeline,

            "derived": entity.body_derived_json or {},

        }



    async def expand_code(self, entity: WorkEntity) -> dict[str, Any]:

        relations = await self._context_relations.list_for_entity(entity.id, min_confidence=0.5)

        pid = str(entity.project_id)

        code_targets: list[dict[str, Any]] = []

        related_tests: list[dict[str, Any]] = []

        seen_tests: set[str] = set()

        prod_file_paths: set[str] = set()



        for rel in relations:

            if rel.to_target_type == "code_symbol":

                symbol = self._intelligence.get_symbol(pid, rel.to_target_id)

                if symbol:

                    file_path = symbol.get("file_path") or ""

                    if file_path and not is_test_file(file_path):

                        prod_file_paths.add(file_path)

                    ctx = self._intelligence.get_symbol_context(pid, rel.to_target_id, hops=2)

                    code_targets.append(

                        {

                            "symbol_id": rel.to_target_id,

                            "qualified_name": symbol.get("qualified_name"),

                            "file_path": file_path,

                            "start_line": symbol.get("start_line"),

                            "end_line": symbol.get("end_line"),

                            "signature": symbol.get("signature"),

                            "confidence": rel.confidence,

                            "source": rel.source,

                            "evidence": rel.evidence_json,

                            "callers": ctx.get("callers") or [],

                            "callees": ctx.get("callees") or [],

                        }

                    )

                    self._collect_tests_for_symbol(

                        pid,

                        rel.to_target_id,

                        rel.confidence,

                        related_tests,

                        seen_tests,

                    )

            elif rel.to_target_type == "code_file":

                file_path = rel.to_target_id

                if file_path and not is_test_file(file_path):

                    prod_file_paths.add(file_path)

                    code_targets.append(

                        {

                            "file_path": file_path,

                            "confidence": rel.confidence,

                            "source": rel.source,

                            "evidence": rel.evidence_json,

                        }

                    )

                    self._collect_tests_for_file(

                        pid, file_path, rel.confidence, related_tests, seen_tests

                    )

                elif file_path and is_test_file(file_path):

                    self._add_test_hit(

                        related_tests,

                        seen_tests,

                        {

                            "file_path": file_path,

                            "confidence": rel.confidence,

                            "source": "path_heuristic",

                        },

                    )



        for file_path in prod_file_paths:

            self._collect_tests_for_file(pid, file_path, 0.6, related_tests, seen_tests)



        return {

            "context_relations": relations,

            "code_targets": sorted(code_targets, key=lambda x: x.get("confidence", 0), reverse=True),

            "related_tests": sorted(related_tests, key=lambda x: x.get("confidence", 0), reverse=True),

        }



    def _collect_tests_for_symbol(

        self,

        project_id: str,

        symbol_id: str,

        base_confidence: float,

        related_tests: list[dict[str, Any]],

        seen_tests: set[str],

    ) -> None:

        for test_sym in self._intelligence.list_test_symbols_for(project_id, symbol_id):

            self._add_test_hit(

                related_tests,

                seen_tests,

                {

                    "symbol_id": test_sym.get("symbol_id"),

                    "qualified_name": test_sym.get("qualified_name"),

                    "file_path": test_sym.get("file_path"),

                    "start_line": test_sym.get("start_line"),

                    "end_line": test_sym.get("end_line"),

                    "confidence": min(0.95, float(base_confidence) + 0.05),

                    "source": "graph_tests",

                    "evidence": {

                        "tests_symbol": symbol_id,

                        "edge_type": EdgeType.TESTS.value,

                    },

                },

            )



    def _collect_tests_for_file(

        self,

        project_id: str,

        prod_file_path: str,

        base_confidence: float,

        related_tests: list[dict[str, Any]],

        seen_tests: set[str],

    ) -> None:

        for test_sym in self._intelligence.list_test_symbols_for_file(project_id, prod_file_path):

            self._add_test_hit(

                related_tests,

                seen_tests,

                {

                    "symbol_id": test_sym.get("symbol_id"),

                    "qualified_name": test_sym.get("qualified_name"),

                    "file_path": test_sym.get("file_path"),

                    "start_line": test_sym.get("start_line"),

                    "end_line": test_sym.get("end_line"),

                    "confidence": min(0.9, float(base_confidence) + 0.03),

                    "source": test_sym.get("source", "graph_tests"),

                    "evidence": {"tests_file": prod_file_path, "edge_type": EdgeType.TESTS.value},

                },

            )



    def _add_test_hit(

        self,

        related_tests: list[dict[str, Any]],

        seen_tests: set[str],

        hit: dict[str, Any],

    ) -> None:

        key = hit.get("symbol_id") or hit.get("file_path")

        if not key or key in seen_tests:

            return

        file_path = hit.get("file_path") or ""

        if file_path and not is_test_file(file_path) and not hit.get("symbol_id"):

            return

        seen_tests.add(key)

        related_tests.append(hit)



    def _looks_like_test_path(self, file_path: str) -> bool:

        return bool(_TEST_PATH_RE.search(file_path)) or is_test_file(file_path)


