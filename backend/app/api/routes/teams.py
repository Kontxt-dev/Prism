from uuid import UUID

from fastapi import APIRouter, Depends, status

from app.api.dependencies import (
    enforce_auth_read_rate_limit,
    enforce_auth_write_rate_limit,
    get_current_user,
    get_user_service,
)
from app.core.exceptions import NotFoundError
from app.db.models.user import User
from app.schemas.team import (
    TeamCreateRequest,
    TeamMemberCreateRequest,
    TeamMemberResponse,
    TeamMemberRoleUpdate,
    TeamResponse,
)
from app.schemas.user import UserResponse
from app.services.user_service import UserService

router = APIRouter(prefix="/teams", tags=["teams"])


async def _team_response(user_service: UserService, org, role: str) -> TeamResponse:
    rows = await user_service._orgs().list_members(org.id)
    members: list[TeamMemberResponse] = []
    for user, membership in rows:
        base = user_service.to_user_response(user)
        members.append(TeamMemberResponse(**base.model_dump(), role=membership.role))
    return TeamResponse(id=org.id, name=org.name, role=role, members=members)


@router.post("", response_model=TeamResponse, status_code=status.HTTP_201_CREATED)
async def create_team(
    body: TeamCreateRequest,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    user_service: UserService = Depends(get_user_service),
) -> TeamResponse:
    org = await user_service.create_team(body.name, current_user.id)
    return await _team_response(user_service, org, "owner")


@router.get("/me", response_model=TeamResponse)
async def get_my_team(
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    current_user: User = Depends(get_current_user),
    user_service: UserService = Depends(get_user_service),
) -> TeamResponse:
    row = await user_service._orgs().get_user_team(current_user.id)
    if row is None:
        raise NotFoundError("Team", str(current_user.id))
    org, membership = row
    return await _team_response(user_service, org, membership.role)


@router.post(
    "/{team_id}/members",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
)
async def add_team_member(
    team_id: UUID,
    body: TeamMemberCreateRequest,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    user_service: UserService = Depends(get_user_service),
) -> UserResponse:
    await user_service.require_team_admin(current_user.id, team_id)
    user = await user_service.create_team_member(
        first_name=body.first_name,
        last_name=body.last_name,
        email=body.email,
        password=body.password,
        role=body.role,
        provisioned_by_user_id=current_user.id,
        org_id=team_id,
    )
    team = await user_service.get_user_team(user.id)
    return user_service.to_user_response(user, team)


@router.patch("/{team_id}/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def update_member_role(
    team_id: UUID,
    user_id: UUID,
    body: TeamMemberRoleUpdate,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    user_service: UserService = Depends(get_user_service),
) -> None:
    await user_service.require_team_admin(current_user.id, team_id)
    await user_service.update_member_role(
        org_id=team_id,
        user_id=user_id,
        role=body.role,
        actor_id=current_user.id,
    )


@router.delete("/{team_id}/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_team_member(
    team_id: UUID,
    user_id: UUID,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    user_service: UserService = Depends(get_user_service),
) -> None:
    await user_service.require_team_admin(current_user.id, team_id)
    await user_service.deactivate_member(
        org_id=team_id, user_id=user_id, actor_id=current_user.id
    )
