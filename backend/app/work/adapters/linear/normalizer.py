"""Normalize Linear GraphQL issues into NormalizedWorkEntity."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from app.work.adapters.base import NormalizedWorkEntity


class LinearNormalizer:
    def normalize_issue(
        self,
        issue: dict[str, Any],
        *,
        team_id: str,
    ) -> NormalizedWorkEntity:
        issue_id = str(issue.get("id") or "")
        identifier = str(issue.get("identifier") or "")
        state = issue.get("state") or {}
        assignee = issue.get("assignee") or {}
        labels_nodes = ((issue.get("labels") or {}).get("nodes")) or []
        labels = [str(n.get("name") or "") for n in labels_nodes if n.get("name")]
        parent = issue.get("parent") or {}

        updated = issue.get("updatedAt")
        source_updated_at: datetime | None = None
        if updated:
            try:
                source_updated_at = datetime.fromisoformat(str(updated).replace("Z", "+00:00"))
            except ValueError:
                source_updated_at = datetime.now(UTC)

        state_type = str(state.get("type") or "").lower()
        entity_type = "epic" if state_type == "backlog" and not parent else "work_item"
        # Linear doesn't have true epics like Jira; keep work_item default.
        entity_type = "work_item"

        return NormalizedWorkEntity(
            entity_type=entity_type,
            provider="linear",
            external_id=f"linear:{issue_id}",
            title=issue.get("title"),
            body_raw=issue.get("description") or "",
            status=state.get("name"),
            external_url=issue.get("url"),
            metadata_json={
                "issue_key": identifier,
                "issue_id": issue_id,
                "team_id": team_id,
                "priority": issue.get("priority"),
                "assignee": assignee.get("name") or assignee.get("email"),
                "assignee_email": assignee.get("email"),
                "labels": labels,
                "state_type": state.get("type"),
                "parent_key": parent.get("identifier"),
                "parent_id": parent.get("id"),
            },
            source_updated_at=source_updated_at or datetime.now(UTC),
            relations=[
                {
                    "type": "parent_of",
                    "target_external_id": f"linear:{parent['id']}",
                }
            ]
            if parent.get("id")
            else [],
        )
