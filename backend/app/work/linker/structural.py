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
        components: list[Any],
        labels: list[str],
    ) -> list[dict[str, Any]]:
        pid = str(project_id)
        files = self._repo.list_files(pid)
        links: list[dict[str, Any]] = []

        domain_terms: list[str] = []
        for c in components:
            if isinstance(c, dict):
                name = c.get("name") or ""
            else:
                name = str(c or "")
            if name:
                domain_terms.append(name.lower().replace(" ", "-").replace("_", "-"))
                domain_terms.append(name.lower().replace(" ", "_"))
        domain_terms.extend([str(label).lower() for label in labels if label])
        # Dedupe
        domain_terms = list(dict.fromkeys(t for t in domain_terms if t and len(t) > 1))

        for file_row in files:
            path = (file_row.get("path") or file_row.get("file_path") or "").replace("\\", "/")
            path_l = path.lower()
            domain = (file_row.get("domain") or "").lower()
            filename = path_l.rsplit("/", 1)[-1]
            best_conf = 0.0
            matched_term = None
            for term in domain_terms:
                term_norm = term.replace("-", "_")
                path_tokens = path_l.replace("-", "_").split("/")
                # Exact directory segment match
                if term_norm in path_tokens or term in path_tokens:
                    conf = 0.85
                elif all(tok and tok in path_l for tok in term_norm.split("_") if len(tok) > 2):
                    conf = 0.75
                elif term_norm in filename or term in filename:
                    conf = 0.65
                elif term in path_l or term in domain:
                    conf = 0.55
                else:
                    continue
                if conf > best_conf:
                    best_conf = conf
                    matched_term = term
            if best_conf >= 0.55 and matched_term:
                links.append(
                    {
                        "to_target_type": "code_file",
                        "to_target_id": file_row.get("path") or file_row.get("file_path"),
                        "relation_type": "targets_module",
                        "confidence": best_conf,
                        "source": "structural",
                        "evidence": {"matched_term": matched_term, "path": path},
                    }
                )

        links.sort(key=lambda r: float(r["confidence"]), reverse=True)
        return links[:10]
