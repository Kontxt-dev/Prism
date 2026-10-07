from __future__ import annotations

import re
from typing import Any

from app.work.adapters.jira.normalizer import JiraNormalizer

_FILE_PATH_RE = re.compile(
    r"(?:^|[\s`'\"(])([\w./-]+\.(?:py|ts|tsx|js|jsx|go|rs|java|rb|php|cs|kt|swift|cpp|c|h))\b",
    re.IGNORECASE,
)
_BRANCH_KEY_RE = re.compile(r"([A-Z][A-Z0-9]+-\d+)")


class ExplicitLinker:
    def __init__(self, intelligence_repo: Any | None = None) -> None:
        self._intelligence = intelligence_repo

    def extract_file_paths(self, text: str) -> list[str]:
        return list(dict.fromkeys(_FILE_PATH_RE.findall(text or "")))

    def extract_issue_keys(self, text: str) -> list[str]:
        return JiraNormalizer.extract_issue_keys(text)

    def extract_branch_keys(self, text: str) -> list[str]:
        return list(dict.fromkeys(_BRANCH_KEY_RE.findall(text or "")))

    def build_links(
        self,
        *,
        entity_id: str,
        title: str | None,
        body: str | None,
        derived: dict[str, Any] | None,
        metadata: dict[str, Any] | None,
        project_id: str | None = None,
    ) -> list[dict[str, Any]]:
        combined = " ".join(
            [
                title or "",
                body or "",
                " ".join((derived or {}).get("entities_mentioned") or []),
            ]
        )
        paths = self.extract_file_paths(combined)
        issue_keys = self.extract_issue_keys(combined)
        branch_keys = self.extract_branch_keys(combined)

        links: list[dict[str, Any]] = []
        for path in paths:
            exists = True
            if self._intelligence is not None and project_id:
                try:
                    exists = bool(self._intelligence.path_exists(project_id, path))
                except Exception:
                    exists = True
            confidence = 0.97 if exists else 0.60
            links.append(
                {
                    "to_target_type": "code_file",
                    "to_target_id": path,
                    "relation_type": "mentions",
                    "confidence": confidence,
                    "source": "explicit",
                    "evidence": {"matched_path": path, "path_verified": exists},
                }
            )

        current_key = (metadata or {}).get("issue_key")
        structured_key = (metadata or {}).get("jira_key")
        mentioned_keys = list(dict.fromkeys(issue_keys + branch_keys))

        if structured_key and structured_key != current_key:
            links.append(
                {
                    "to_target_type": "work_reference",
                    "to_target_id": f"jira:{structured_key}",
                    "relation_type": "relates_to",
                    "confidence": 0.95,
                    "source": "explicit",
                    "evidence": {"issue_key": structured_key, "field": "jira_key"},
                }
            )

        for key in mentioned_keys:
            if key == current_key or key == structured_key:
                continue
            links.append(
                {
                    "to_target_type": "work_reference",
                    "to_target_id": f"jira:{key}",
                    "relation_type": "relates_to",
                    "confidence": 0.9,
                    "source": "explicit",
                    "evidence": {"issue_key": key},
                }
            )

        return links
