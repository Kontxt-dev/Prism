from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from typing import Any

from app.work.adapters.base import NormalizedWorkEntity

_ISSUE_KEY_RE = re.compile(r"\b([A-Z][A-Z0-9]+-\d+)\b", re.IGNORECASE)
_CONFLUENCE_RE = re.compile(
    r"https?://[a-zA-Z0-9.-]+\.atlassian\.net/wiki/[^\s\])\"']+",
    re.IGNORECASE,
)


def _looks_like_sprint_object(value: Any) -> bool:
    if not isinstance(value, dict):
        return False
    return bool(value.get("id")) and ("state" in value or "goal" in value or "startDate" in value)


def _parse_sprint_item(item: Any) -> dict[str, Any] | None:
    if isinstance(item, str):
        try:
            item = json.loads(item)
        except json.JSONDecodeError:
            return None
    if not isinstance(item, dict):
        return None
    if not _looks_like_sprint_object(item):
        return None
    state = str(item.get("state") or "").lower()
    return {
        "id": str(item.get("id") or ""),
        "name": str(item.get("name") or ""),
        "state": state,
        "active": state == "active",
    }


def _extract_sprints(
    fields: dict[str, Any],
    *,
    sprint_field_id: str | None = None,
) -> list[dict[str, Any]]:
    sprints: list[dict[str, Any]] = []

    def consume(value: Any) -> None:
        if value is None:
            return
        if isinstance(value, list):
            for item in value:
                parsed = _parse_sprint_item(item)
                if parsed and parsed.get("name"):
                    sprints.append(parsed)
        else:
            parsed = _parse_sprint_item(value)
            if parsed and parsed.get("name"):
                sprints.append(parsed)

    if sprint_field_id:
        consume(fields.get(sprint_field_id))
        return _dedupe_sprints(sprints)

    for key, value in fields.items():
        if not key.startswith("customfield"):
            continue
        if isinstance(value, list):
            for item in value:
                if _looks_like_sprint_object(item) or (
                    isinstance(item, str) and item.strip().startswith("{")
                ):
                    consume(item)
        elif _looks_like_sprint_object(value) or (
            isinstance(value, str) and value.strip().startswith("{")
        ):
            consume(value)

    return _dedupe_sprints(sprints)


def _dedupe_sprints(sprints: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for sprint in sprints:
        key = sprint.get("id") or sprint.get("name")
        if not key or key in seen:
            continue
        seen.add(str(key))
        out.append(sprint)
    return out


def _sprint_names(sprints: list[dict[str, Any]]) -> list[str]:
    return [s["name"] for s in sprints if s.get("name")]


def _extract_confluence_links(*texts: str) -> list[str]:
    found: list[str] = []
    for text in texts:
        found.extend(_CONFLUENCE_RE.findall(text or ""))
    return list(dict.fromkeys(found))


def _extract_attachments(fields: dict[str, Any], site_url: str) -> list[dict[str, str]]:
    base = site_url.rstrip("/")
    out: list[dict[str, str]] = []
    for att in fields.get("attachment") or []:
        filename = att.get("filename")
        if not filename:
            continue
        out.append(
            {
                "filename": filename,
                "url": att.get("content") or f"{base}/attachment/{att.get('id', '')}",
                "mime_type": att.get("mimeType") or "",
            }
        )
    return out


def _permission_from_security(
    security: dict[str, Any] | None, *, assignee: dict, reporter: dict, project_key: str
) -> dict[str, Any]:
    if not security:
        return {
            "visibility": "project",
            "project_key": project_key,
            "assignee_account_id": assignee.get("accountId"),
            "reporter_account_id": reporter.get("accountId"),
            "allowed_users": [
                uid for uid in [assignee.get("accountId"), reporter.get("accountId")] if uid
            ],
        }
    return {
        "visibility": "restricted",
        "security_level": security.get("name"),
        "security_level_id": security.get("id"),
        "project_key": project_key,
        "assignee_account_id": assignee.get("accountId"),
        "reporter_account_id": reporter.get("accountId"),
        "allowed_users": [
            uid for uid in [assignee.get("accountId"), reporter.get("accountId")] if uid
        ],
    }


def _parse_jira_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _adf_to_text(node: Any) -> str:
    try:
        from app.work.adapters.jira.adf_rich import adf_to_markdown

        rich = adf_to_markdown(node)
        if rich and rich.strip():
            return rich.strip()
    except Exception:
        pass
    if node is None:
        return ""
    if isinstance(node, str):
        return node
    if isinstance(node, list):
        return " ".join(_adf_to_text(item) for item in node).strip()
    if not isinstance(node, dict):
        return ""

    node_type = node.get("type")
    if node_type == "text":
        return str(node.get("text", ""))
    if node_type == "hardBreak":
        return "\n"

    parts: list[str] = []
    if "content" in node:
        parts.append(_adf_to_text(node["content"]))
    return " ".join(p for p in parts if p).strip()


def _issue_url(site_url: str, issue_key: str) -> str:
    base = site_url.rstrip("/")
    return f"{base}/browse/{issue_key}"


class JiraNormalizer:
    def normalize_issue(
        self,
        raw: dict[str, Any],
        *,
        site_url: str,
        project_key: str,
        cloud_id: str,
        status_history: list[dict[str, Any]] | None = None,
        sprint_field_id: str | None = None,
        comment_bodies: list[str] | None = None,
        external_docs: list[dict[str, Any]] | None = None,
    ) -> list[NormalizedWorkEntity]:
        fields = raw.get("fields") or {}
        issue_key = raw.get("key") or ""
        issue_id = raw.get("id") or issue_key
        summary = fields.get("summary") or ""
        description = _adf_to_text(fields.get("description"))
        status = (fields.get("status") or {}).get("name")
        issue_type = (fields.get("issuetype") or {}).get("name") or "Task"
        priority = (fields.get("priority") or {}).get("name")
        assignee = fields.get("assignee") or {}
        reporter = fields.get("reporter") or {}
        labels = fields.get("labels") or []
        components = [c.get("name") for c in (fields.get("components") or []) if c.get("name")]
        parent = fields.get("parent") or {}
        parent_key = parent.get("key")
        fix_versions = [v.get("name") for v in (fields.get("fixVersions") or []) if v.get("name")]
        affected_versions = [v.get("name") for v in (fields.get("versions") or []) if v.get("name")]
        sprints = _extract_sprints(fields, sprint_field_id=sprint_field_id)
        sprint_names = _sprint_names(sprints)
        attachments = _extract_attachments(fields, site_url)
        confluence_links = _extract_confluence_links(description, *(comment_bodies or []))
        security = fields.get("security")

        permission_snapshot = _permission_from_security(
            security,
            assignee=assignee,
            reporter=reporter,
            project_key=project_key,
        )

        entity_type = "epic" if issue_type.lower() == "epic" else "work_item"
        external_id = f"jira:{issue_key}"

        metadata: dict[str, Any] = {
            "issue_key": issue_key,
            "issue_id": issue_id,
            "issue_type": issue_type,
            "priority": priority,
            "assignee": assignee.get("displayName"),
            "assignee_account_id": assignee.get("accountId"),
            "reporter": reporter.get("displayName"),
            "reporter_account_id": reporter.get("accountId"),
            "labels": labels,
            "components": components,
            "project_key": project_key,
            "cloud_id": cloud_id,
            "parent_key": parent_key,
            "sprints": sprints,
            "sprint_names": sprint_names,
            "fix_versions": fix_versions,
            "affected_versions": affected_versions,
            "attachments": attachments,
            "confluence_links": confluence_links,
            "external_docs": external_docs or [],
            "status_history": status_history or [],
            "security_level": (security or {}).get("name"),
        }

        entities: list[NormalizedWorkEntity] = [
            NormalizedWorkEntity(
                entity_type=entity_type,
                provider="jira",
                external_id=external_id,
                title=summary,
                body_raw=description,
                status=status,
                external_url=_issue_url(site_url, issue_key),
                metadata_json=metadata,
                permission_snapshot_json=permission_snapshot,
                source_updated_at=_parse_jira_datetime(fields.get("updated")),
                relations=[],
            )
        ]

        if parent_key:
            entities[0].relations.append(
                {
                    "relation_type": "parent_of",
                    "target_external_id": f"jira:{parent_key}",
                    "confidence": 1.0,
                    "source": "explicit",
                }
            )

        for link in fields.get("issuelinks") or []:
            link_type = (link.get("type") or {}).get("name") or "relates"
            outward = link.get("outwardIssue")
            inward = link.get("inwardIssue")
            target = outward or inward
            if target and target.get("key"):
                rel_type = "blocks" if "block" in link_type.lower() else "relates_to"
                entities[0].relations.append(
                    {
                        "relation_type": rel_type,
                        "target_external_id": f"jira:{target['key']}",
                        "confidence": 1.0,
                        "source": "explicit",
                        "evidence": {"link_type": link_type},
                    }
                )

        for doc in external_docs or []:
            page_id = doc.get("page_id")
            if not page_id:
                continue
            body_text = doc.get("body_text") or ""
            entities.append(
                NormalizedWorkEntity(
                    entity_type="document",
                    provider="jira",
                    external_id=f"jira:{issue_key}:confluence:{page_id}",
                    title=doc.get("title") or f"Confluence page {page_id}",
                    body_raw=body_text,
                    status=None,
                    external_url=doc.get("url"),
                    metadata_json={
                        "issue_key": issue_key,
                        "page_id": page_id,
                        "source": "confluence",
                        "project_key": project_key,
                        "cloud_id": cloud_id,
                    },
                    permission_snapshot_json=permission_snapshot,
                    source_updated_at=_parse_jira_datetime(fields.get("updated")),
                    relations=[
                        {
                            "relation_type": "relates_to",
                            "target_external_id": external_id,
                            "confidence": 1.0,
                            "source": "explicit",
                            "evidence": {"document_type": "confluence"},
                        }
                    ],
                )
            )

        return entities

    def parse_status_history(self, changelog: dict[str, Any]) -> list[dict[str, Any]]:
        history: list[dict[str, Any]] = []
        for entry in changelog.get("histories") or []:
            author = (entry.get("author") or {}).get("displayName")
            created = entry.get("created")
            for item in entry.get("items") or []:
                if item.get("field") != "status":
                    continue
                history.append(
                    {
                        "from": item.get("fromString"),
                        "to": item.get("toString"),
                        "at": created,
                        "author": author,
                    }
                )
        return history[-20:]

    def normalize_comment(
        self,
        raw: dict[str, Any],
        *,
        issue_key: str,
        site_url: str,
        project_key: str,
        cloud_id: str,
    ) -> NormalizedWorkEntity:
        comment_id = raw.get("id") or ""
        body = _adf_to_text(raw.get("body"))
        author = (raw.get("author") or {}).get("displayName")
        return NormalizedWorkEntity(
            entity_type="comment",
            provider="jira",
            external_id=f"jira:{issue_key}:comment:{comment_id}",
            title=f"Comment on {issue_key}",
            body_raw=body,
            status=None,
            external_url=_issue_url(site_url, issue_key),
            metadata_json={
                "issue_key": issue_key,
                "comment_id": comment_id,
                "author": author,
                "project_key": project_key,
                "cloud_id": cloud_id,
            },
            permission_snapshot_json={"visibility": "project", "project_key": project_key},
            source_updated_at=_parse_jira_datetime(raw.get("updated") or raw.get("created")),
            relations=[
                {
                    "relation_type": "comment_on",
                    "target_external_id": f"jira:{issue_key}",
                    "confidence": 1.0,
                    "source": "explicit",
                }
            ],
        )

    @staticmethod
    def extract_issue_keys(text: str) -> list[str]:
        return list(dict.fromkeys(_ISSUE_KEY_RE.findall(text or "")))
