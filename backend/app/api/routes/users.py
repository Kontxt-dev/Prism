from uuid import UUID

from fastapi import APIRouter, Depends, status

from app.api.dependencies import get_current_user, get_user_service
from app.core.exceptions import NotFoundError
from app.db.models.user import User
from app.schemas.user import ApiKeyIssueResponse, UserRegisterRequest, UserResponse
from app.services.user_service import UserService

router = APIRouter(prefix="/users", tags=["users"])


@router.post(
    "/register",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
)
async def register_user(
    body: UserRegisterRequest,
    user_service: UserService = Depends(get_user_service),
) -> UserResponse:
    user = await user_service.register(body.email)
    return UserResponse.model_validate(user)


@router.post(
    "/{user_id}/api-key",
    response_model=ApiKeyIssueResponse,
    status_code=status.HTTP_201_CREATED,
)
async def issue_api_key(
    user_id: UUID,
    user_service: UserService = Depends(get_user_service),
) -> ApiKeyIssueResponse:
    user, api_key = await user_service.issue_api_key(str(user_id))
    return ApiKeyIssueResponse(
        user_id=user.id,
        api_key=api_key,
        api_key_prefix=user.api_key_prefix or "",
    )


@router.get("/me", response_model=UserResponse)
async def get_current_user_profile(
    current_user: User = Depends(get_current_user),
) -> UserResponse:
    return UserResponse.model_validate(current_user)


@router.get("/{user_id}", response_model=UserResponse)
async def get_user(
    user_id: UUID,
    _current_user: User = Depends(get_current_user),
    user_service: UserService = Depends(get_user_service),
) -> UserResponse:
    user = await user_service.get_by_id(str(user_id))
    if user is None:
        raise NotFoundError("User", str(user_id))
    return UserResponse.model_validate(user)
