from uuid import UUID

from fastapi import APIRouter, Depends, status

from app.api.dependencies import (
    enforce_auth_read_rate_limit,
    enforce_auth_write_rate_limit,
    enforce_register_rate_limit,
    get_current_user,
    get_user_service,
)
from app.core.access import require_same_user
from app.core.exceptions import NotFoundError
from app.db.models.user import User
from app.schemas.user import ApiKeyIssueResponse, UserRegisterRequest, UserRegisterResponse, UserResponse
from app.services.user_service import UserService

router = APIRouter(prefix="/users", tags=["users"])


@router.post(
    "/register",
    response_model=UserRegisterResponse,
    status_code=status.HTTP_201_CREATED,
)
async def register_user(
    body: UserRegisterRequest,
    _rate_limit: None = Depends(enforce_register_rate_limit),
    user_service: UserService = Depends(get_user_service),
) -> UserRegisterResponse:
    user, api_key = await user_service.register(body.email)
    return UserRegisterResponse(
        id=user.id,
        email=user.email,
        is_active=user.is_active,
        created_at=user.created_at,
        api_key=api_key,
        api_key_prefix=user.api_key_prefix or "",
    )


@router.post(
    "/{user_id}/api-key",
    response_model=ApiKeyIssueResponse,
    status_code=status.HTTP_201_CREATED,
)
async def issue_api_key(
    user_id: UUID,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    user_service: UserService = Depends(get_user_service),
) -> ApiKeyIssueResponse:
    require_same_user(current_user, user_id)
    user, api_key = await user_service.issue_api_key(str(user_id))
    return ApiKeyIssueResponse(
        user_id=user.id,
        api_key=api_key,
        api_key_prefix=user.api_key_prefix or "",
    )


@router.get("/me", response_model=UserResponse)
async def get_current_user_profile(
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    current_user: User = Depends(get_current_user),
) -> UserResponse:
    return UserResponse.model_validate(current_user)


@router.get("/{user_id}", response_model=UserResponse)
async def get_user(
    user_id: UUID,
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    current_user: User = Depends(get_current_user),
    user_service: UserService = Depends(get_user_service),
) -> UserResponse:
    require_same_user(current_user, user_id)
    user = await user_service.get_by_id_for_user(str(user_id), current_user.id)
    if user is None:
        raise NotFoundError("User", str(user_id))
    return UserResponse.model_validate(user)
