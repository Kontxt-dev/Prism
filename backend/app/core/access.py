from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ForbiddenError, NotFoundError
from app.core.roles import role_gte
from app.db.models.organization import OrganizationMembership
from app.db.models.project import Project
from app.db.models.user import User


def require_same_user(current_user: User, resource_user_id: UUID) -> None:
    if current_user.id != resource_user_id:
        raise ForbiddenError("You do not have access to this resource")


async def get_membership_role(
    user_id: UUID,
    organization_id: UUID,
    session: AsyncSession,
) -> str | None:
    result = await session.execute(
        select(OrganizationMembership.role).where(
            OrganizationMembership.organization_id == organization_id,
            OrganizationMembership.user_id == user_id,
        )
    )
    return result.scalar_one_or_none()


async def require_project_access(
    user_id: UUID,
    project: Project,
    session: AsyncSession,
    *,
    min_role: str = "member",
) -> None:
    if getattr(project, "is_overlay", False) and project.user_id != user_id:
        raise NotFoundError("Project", str(project.id))
    if project.user_id == user_id:
        return
    if project.organization_id:
        role = await get_membership_role(user_id, project.organization_id, session)
        if role and role_gte(role, min_role):
            return
    raise NotFoundError("Project", str(project.id))


async def load_project_for_user(
    session: AsyncSession,
    user_id: UUID,
    project_id: UUID,
    *,
    min_role: str = "member",
) -> Project:
    result = await session.execute(select(Project).where(Project.id == project_id))
    project = result.scalar_one_or_none()
    if project is None:
        raise NotFoundError("Project", str(project_id))
    await require_project_access(user_id, project, session, min_role=min_role)
    return project
