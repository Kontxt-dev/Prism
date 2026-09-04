from uuid import UUID

from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError, UnauthorizedError
from app.core.logging import bind_context, get_logger
from app.core.roles import MEMBER_ROLES, role_gte
from app.core.security import (
    extract_stored_prefix,
    generate_api_key,
    hash_api_key,
    hash_password,
    verify_api_key,
    verify_password,
)
from app.db.models.organization import Organization, OrganizationMembership
from app.db.models.oauth_connection import OAuthConnection
from app.db.models.project import Project
from app.db.models.user import User
from app.repositories.organization_repository import OrganizationRepository
from app.repositories.user_repository import UserRepository
from app.schemas.user import TeamSummary, UserResponse

logger = get_logger(__name__)


class UserService:
    def __init__(self, user_repository: UserRepository) -> None:
        self._users = user_repository

    async def register_account(
        self,
        *,
        email: str,
        password: str,
        full_name: str,
        company: str | None,
        job_title: str | None,
        terms_version: str,
    ) -> User:
        normalized_email = email.strip().lower()
        normalized_name = full_name.strip()

        existing = await self._users.get_by_email(normalized_email)
        if existing is not None:
            raise ConflictError(f"An account with email {normalized_email} already exists")

        user = await self._users.create_account(
            email=normalized_email,
            password_hash=hash_password(password),
            full_name=normalized_name,
            company=company.strip() if company else None,
            job_title=job_title.strip() if job_title else None,
            terms_version=terms_version,
        )

        bind_context(user_id=str(user.id))
        logger.info("user.registered", email=user.email)

        return user

    async def login(self, *, email: str, password: str) -> User:
        normalized_email = email.strip().lower()
        user = await self._users.get_by_email(normalized_email)

        if user is None or user.password_hash is None:
            raise UnauthorizedError("Invalid email or password")

        if not verify_password(password, user.password_hash):
            raise UnauthorizedError("Invalid email or password")

        if not user.is_active:
            raise UnauthorizedError("Account is inactive")

        bind_context(user_id=str(user.id))
        logger.info("user.logged_in", email=user.email)

        return user

    async def get_by_id(self, user_id: str) -> User | None:
        return await self._users.get_by_id(UUID(user_id))

    async def get_by_id_for_user(self, user_id: str, owner_id: UUID) -> User | None:
        user = await self._users.get_by_id(UUID(user_id))
        if user is None or user.id != owner_id:
            return None
        return user

    async def issue_api_key(self, user_id: str) -> tuple[User, str]:
        user = await self._users.get_by_id(UUID(user_id))
        if user is None:
            raise NotFoundError("User", user_id)
        if user.api_key_hash is not None:
            raise ConflictError("An API key has already been issued for this user")

        api_key = generate_api_key()
        prefix = extract_stored_prefix(api_key)
        key_hash = hash_api_key(api_key)
        user = await self._users.set_api_key(
            user.id,
            api_key_hash=key_hash,
            api_key_prefix=prefix,
        )

        bind_context(user_id=str(user.id))
        logger.info("user.api_key_issued", api_key_prefix=prefix)

        return user, api_key

    async def authenticate_by_api_key(self, api_key: str) -> User | None:
        prefix = extract_stored_prefix(api_key)
        user = await self._users.get_by_api_key_prefix(prefix)
        if user is None or user.api_key_hash is None:
            return None
        if not verify_api_key(api_key, user.api_key_hash):
            return None
        return user

    def _orgs(self) -> OrganizationRepository:
        return OrganizationRepository(self._users.session)

    async def get_user_team(self, user_id: UUID) -> TeamSummary | None:
        row = await self._orgs().get_user_team(user_id)
        if row is None:
            return None
        org, membership = row
        return TeamSummary(id=org.id, name=org.name, role=membership.role)

    def to_user_response(self, user: User, team: TeamSummary | None = None) -> UserResponse:
        payload = UserResponse.model_validate(user)
        if team is not None:
            payload.team = team
        return payload

    async def to_user_response_with_team(self, user: User) -> UserResponse:
        team = await self.get_user_team(user.id)
        return self.to_user_response(user, team)

    async def create_team(self, name: str, owner_user_id: UUID) -> Organization:
        existing = await self._orgs().get_user_team(owner_user_id)
        if existing is not None:
            raise ConflictError("You already belong to a team")
        trimmed = name.strip()
        if not trimmed:
            from app.core.exceptions import ValidationError

            raise ValidationError("Team name is required")
        org = Organization(name=trimmed, created_by_user_id=owner_user_id)
        org = await self._orgs().add(org)
        membership = OrganizationMembership(
            organization_id=org.id,
            user_id=owner_user_id,
            role="owner",
        )
        await self._orgs().add_membership(membership)
        session = self._users.session
        from sqlalchemy import update

        await session.execute(
            update(Project)
            .where(
                Project.user_id == owner_user_id,
                Project.organization_id.is_(None),
                Project.github_repo_full_name.is_not(None),
                Project.is_overlay.is_(False),
            )
            .values(organization_id=org.id)
        )
        await session.execute(
            update(OAuthConnection)
            .where(
                OAuthConnection.user_id == owner_user_id,
                OAuthConnection.organization_id.is_(None),
            )
            .values(organization_id=org.id, connected_by_user_id=owner_user_id)
        )
        await session.flush()
        logger.info("team.created", organization_id=str(org.id), owner_id=str(owner_user_id))
        return org

    async def create_team_member(
        self,
        *,
        first_name: str,
        last_name: str,
        email: str,
        password: str,
        role: str,
        provisioned_by_user_id: UUID,
        org_id: UUID,
    ) -> User:
        if role not in MEMBER_ROLES or role == "owner":
            from app.core.exceptions import ValidationError

            raise ValidationError("Role must be admin, member, or viewer")
        normalized_email = email.strip().lower()
        existing = await self._users.get_by_email(normalized_email)
        if existing is not None:
            raise ConflictError(f"An account with email {normalized_email} already exists")
        first = first_name.strip()
        last = last_name.strip()
        full_name = f"{first} {last}".strip()
        user = User(
            email=normalized_email,
            password_hash=hash_password(password),
            full_name=full_name or None,
            first_name=first or None,
            last_name=last or None,
            is_active=True,
            must_change_password=True,
            provisioned_by_user_id=provisioned_by_user_id,
        )
        user = await self._users.add(user)
        membership = OrganizationMembership(
            organization_id=org_id,
            user_id=user.id,
            role=role,
        )
        await self._orgs().add_membership(membership)
        logger.info(
            "team.member_provisioned",
            organization_id=str(org_id),
            user_id=str(user.id),
            role=role,
        )
        return user

    async def change_password(
        self, user_id: UUID, current_password: str, new_password: str
    ) -> User:
        user = await self._users.get_by_id(user_id)
        if user is None or user.password_hash is None:
            raise UnauthorizedError("Invalid email or password")
        if not user.must_change_password:
            if not current_password or not verify_password(current_password, user.password_hash):
                raise UnauthorizedError("Current password is incorrect")
        user.password_hash = hash_password(new_password)
        user.must_change_password = False
        await self._users.session.flush()
        logger.info("user.password_changed", user_id=str(user.id))
        return user

    async def require_team_admin(
        self, user_id: UUID, organization_id: UUID | None = None
    ) -> tuple[Organization, OrganizationMembership]:
        row = await self._orgs().get_user_team(user_id)
        if row is None:
            if organization_id is not None:
                raise ForbiddenError("Admin role required")
            return None
        org, membership = row
        if organization_id is not None and org.id != organization_id:
            membership = await self._orgs().get_membership(user_id, organization_id)
            org_obj = await self._orgs().get_by_id(organization_id)
            if membership is None or org_obj is None:
                raise NotFoundError("Team", str(organization_id))
            org = org_obj
        if not role_gte(membership.role, "admin"):
            raise ForbiddenError("Admin role required")
        return org, membership

    async def update_member_role(
        self, *, org_id: UUID, user_id: UUID, role: str, actor_id: UUID
    ) -> OrganizationMembership:
        if role not in MEMBER_ROLES:
            from app.core.exceptions import ValidationError

            raise ValidationError("Invalid role")
        membership = await self._orgs().get_membership(user_id, org_id)
        if membership is None:
            raise NotFoundError("Member", str(user_id))
        if membership.role == "owner" and role != "owner":
            owners = await self._orgs().count_owners(org_id)
            if owners <= 1:
                raise ConflictError("Cannot demote the last owner")
        if role == "owner" and membership.user_id != actor_id:
            actor = await self._orgs().get_membership(actor_id, org_id)
            if actor is None or actor.role != "owner":
                raise ForbiddenError("Only an owner can assign the owner role")
        membership.role = role
        await self._users.session.flush()
        return membership

    async def deactivate_member(
        self, *, org_id: UUID, user_id: UUID, actor_id: UUID
    ) -> None:
        if user_id == actor_id:
            raise ConflictError("You cannot remove yourself")
        membership = await self._orgs().get_membership(user_id, org_id)
        if membership is None:
            raise NotFoundError("Member", str(user_id))
        if membership.role == "owner":
            owners = await self._orgs().count_owners(org_id)
            if owners <= 1:
                raise ConflictError("Cannot remove the last owner")
        user = await self._users.get_by_id(user_id)
        if user is not None:
            user.is_active = False
        await self._orgs().delete_membership(membership)
