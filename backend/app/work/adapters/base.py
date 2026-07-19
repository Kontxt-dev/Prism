from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol


@dataclass
class NormalizedWorkEntity:
    entity_type: str
    provider: str
    external_id: str
    title: str | None
    body_raw: str | None
    status: str | None
    external_url: str | None
    metadata_json: dict[str, Any] = field(default_factory=dict)
    permission_snapshot_json: dict[str, Any] = field(default_factory=dict)
    source_updated_at: datetime | None = None
    relations: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class RawChange:
    provider: str
    external_id: str
    change_type: str
    payload: dict[str, Any]
    occurred_at: datetime | None = None


class WorkManagementAdapter(Protocol):
    provider: str

    async def discover_workspaces(self, user_id: Any) -> list[dict[str, Any]]: ...

    async def discover_projects(
        self, user_id: Any, workspace_id: str
    ) -> list[dict[str, Any]]: ...

    async def fetch_changes(
        self,
        user_id: Any,
        *,
        workspace_id: str,
        project_key: str,
        cursor: str | None,
        cold: bool = False,
    ) -> tuple[list[NormalizedWorkEntity], str | None]: ...

    def normalize_issue(self, raw: dict[str, Any], *, workspace_id: str, project_key: str) -> list[NormalizedWorkEntity]: ...
