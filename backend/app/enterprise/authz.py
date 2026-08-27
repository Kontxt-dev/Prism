"""Enterprise tenancy, ACL-aware authorization, and append-only audit."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Iterable
from uuid import UUID, uuid4


class RepoRole(StrEnum):
    OWNER = "owner"
    ADMIN = "admin"
    WRITE = "write"
    READ = "read"
    NONE = "none"


_ROLE_RANK = {
    RepoRole.NONE: 0,
    RepoRole.READ: 1,
    RepoRole.WRITE: 2,
    RepoRole.ADMIN: 3,
    RepoRole.OWNER: 4,
}


@dataclass(frozen=True)
class AuthContext:
    """Verified authorization context — never trust client-supplied tenant IDs."""

    user_id: str
    tenant_id: str | None
    group_ids: tuple[str, ...] = ()
    repository_grants: dict[str, RepoRole] = field(default_factory=dict)
    policy_version: str = "v1"
    data_classification: str = "internal"
    purpose: str = "code_intelligence"


@dataclass
class Organization:
    id: str
    name: str
    created_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())


@dataclass
class Membership:
    organization_id: str
    user_id: str
    role: RepoRole = RepoRole.READ


@dataclass
class RepositoryGrant:
    organization_id: str
    repository_id: str
    principal_id: str  # user or group
    principal_kind: str  # user|group|service
    role: RepoRole


@dataclass
class AuditEvent:
    event_id: str
    actor_user_id: str
    tenant_id: str | None
    action: str
    resource_type: str
    resource_id: str
    policy_version: str
    correlation_id: str | None
    details: dict[str, Any]
    created_at: str


class AuthorizationService:
    """Mandatory authorization predicates for every retrieval channel."""

    def __init__(self) -> None:
        self._orgs: dict[str, Organization] = {}
        self._memberships: list[Membership] = []
        self._grants: list[RepositoryGrant] = []
        self._audit: list[AuditEvent] = []
        # Maps legacy user-owned project_id -> owning user (bootstrap path).
        self._legacy_owners: dict[str, str] = {}

    def create_organization(self, name: str, owner_user_id: str | UUID) -> Organization:
        org = Organization(id=str(uuid4()), name=name)
        self._orgs[org.id] = org
        self._memberships.append(
            Membership(organization_id=org.id, user_id=str(owner_user_id), role=RepoRole.OWNER)
        )
        return org

    def register_legacy_project_owner(self, project_id: str | UUID, user_id: str | UUID) -> None:
        self._legacy_owners[str(project_id)] = str(user_id)

    def grant_repository(
        self,
        *,
        organization_id: str,
        repository_id: str | UUID,
        principal_id: str | UUID,
        role: RepoRole,
        principal_kind: str = "user",
    ) -> RepositoryGrant:
        grant = RepositoryGrant(
            organization_id=organization_id,
            repository_id=str(repository_id),
            principal_id=str(principal_id),
            principal_kind=principal_kind,
            role=role,
        )
        self._grants.append(grant)
        return grant

    def build_context(
        self,
        *,
        user_id: str | UUID,
        tenant_id: str | None = None,
        group_ids: Iterable[str] | None = None,
    ) -> AuthContext:
        uid = str(user_id)
        groups = tuple(group_ids or ())
        grants: dict[str, RepoRole] = {}
        for grant in self._grants:
            if tenant_id and grant.organization_id != tenant_id:
                continue
            if grant.principal_kind == "user" and grant.principal_id == uid:
                grants[grant.repository_id] = _max_role(
                    grants.get(grant.repository_id, RepoRole.NONE), grant.role
                )
            elif grant.principal_kind == "group" and grant.principal_id in groups:
                grants[grant.repository_id] = _max_role(
                    grants.get(grant.repository_id, RepoRole.NONE), grant.role
                )
        # Legacy single-user ownership.
        for project_id, owner in self._legacy_owners.items():
            if owner == uid:
                grants[project_id] = _max_role(grants.get(project_id, RepoRole.NONE), RepoRole.OWNER)
        return AuthContext(
            user_id=uid,
            tenant_id=tenant_id,
            group_ids=groups,
            repository_grants=grants,
        )

    def can_read_repository(self, ctx: AuthContext, repository_id: str | UUID) -> bool:
        role = ctx.repository_grants.get(str(repository_id), RepoRole.NONE)
        return _ROLE_RANK[role] >= _ROLE_RANK[RepoRole.READ]

    def filter_repository_ids(
        self, ctx: AuthContext, repository_ids: Iterable[str | UUID]
    ) -> list[str]:
        return [str(rid) for rid in repository_ids if self.can_read_repository(ctx, rid)]

    def authorize_evidence(
        self,
        ctx: AuthContext,
        evidence: list[dict[str, Any]],
        *,
        repository_key: str = "project_id",
    ) -> list[dict[str, Any]]:
        """Drop unauthorized evidence before prompt construction."""
        out: list[dict[str, Any]] = []
        for row in evidence:
            rid = row.get(repository_key) or row.get("repository_id")
            if rid is None:
                continue
            if self.can_read_repository(ctx, rid):
                out.append(row)
        return out

    def qdrant_acl_filter(self, ctx: AuthContext) -> dict[str, Any]:
        """Metadata filter applied inside vector search (pre-ranking)."""
        allowed = sorted(rid for rid, role in ctx.repository_grants.items() if _ROLE_RANK[role] >= 1)
        filt: dict[str, Any] = {"must": [{"key": "project_id", "match": {"any": allowed}}]}
        if ctx.tenant_id:
            filt["must"].append({"key": "tenant_id", "match": {"value": ctx.tenant_id}})
        return filt

    def audit(
        self,
        *,
        ctx: AuthContext,
        action: str,
        resource_type: str,
        resource_id: str,
        details: dict[str, Any] | None = None,
        correlation_id: str | None = None,
    ) -> AuditEvent:
        # Never persist secret material in audit details.
        safe = _scrub_secrets(details or {})
        event = AuditEvent(
            event_id=str(uuid4()),
            actor_user_id=ctx.user_id,
            tenant_id=ctx.tenant_id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            policy_version=ctx.policy_version,
            correlation_id=correlation_id,
            details=safe,
            created_at=datetime.now(UTC).isoformat(),
        )
        self._audit.append(event)
        return event

    def list_audit(self, *, tenant_id: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        rows = self._audit
        if tenant_id:
            rows = [e for e in rows if e.tenant_id == tenant_id]
        return [asdict(e) for e in rows[-limit:]]


def _max_role(a: RepoRole, b: RepoRole) -> RepoRole:
    return a if _ROLE_RANK[a] >= _ROLE_RANK[b] else b


_SECRET_KEYS = {"password", "token", "secret", "api_key", "authorization", "private_key"}


def _scrub_secrets(payload: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in payload.items():
        if key.lower() in _SECRET_KEYS or any(s in key.lower() for s in _SECRET_KEYS):
            out[key] = "<redacted>"
        elif isinstance(value, dict):
            out[key] = _scrub_secrets(value)
        elif isinstance(value, list):
            out[key] = [
                _scrub_secrets(v) if isinstance(v, dict) else v for v in value
            ]
        else:
            out[key] = value
    return out


def derive_data_key(master_key: str, tenant_id: str) -> str:
    """Per-tenant key material separate from JWT signing secrets."""
    digest = hashlib.sha256(f"{master_key}:tenant:{tenant_id}".encode()).hexdigest()
    return digest


_authz = AuthorizationService()


def get_authorization_service() -> AuthorizationService:
    return _authz
