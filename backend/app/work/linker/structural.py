from __future__ import annotations

from typing import Any
from uuid import UUID

from app.intelligence.repository import IntelligenceRepository


class StructuralLinker:
    def __init__(self, intelligence_repo: IntelligenceRepository) -> None:
        self._repo = intelligence_repo

    def build_links(
        self,
        *,
        project_id: UUID,
        components: list[str],
        labels: list[str],
    ) -> list[dict[str, Any]]:
        pid = str(project_id)
        files = self._repo.list_files(pid)
        links: list[dict[str, Any]] = []
        domain_terms = [c.lower().replace(" ", "_") for c in components] + [
            label.lower() for label in labels
        ]

        for file_row in files:
            path = (file_row.get("path") or "").lower()
            domain = (file_row.get("domain") or "").lower()
            for term in domain_terms:
                if not term:
                    continue
                if term in path or term in domain:
                    links.append(
                        {
                            "to_target_type": "code_file",
                            "to_target_id": file_row["path"],
                            "relation_type": "targets_module",
                            "confidence": 0.75,
                            "source": "structural",
                            "evidence": {"matched_term": term, "path": file_row["path"]},
                        }
                    )
                    break
        return links[:10]
