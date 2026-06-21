from uuid import UUID

from fastapi import APIRouter, Depends, Request, status

from app.api.dependencies import (
    enforce_auth_read_rate_limit,
    enforce_auth_write_rate_limit,
    enforce_register_rate_limit,
    get_current_user,
    get_onboarding_service,
    get_session_service,
    get_user_preference_service,
    get_user_service,
)
from app.core.access import require_same_user
from app.core.exceptions import NotFoundError, UnauthorizedError
from app.core.security import decode_access_token
from app.db.models.user import User
from app.schemas.onboarding import OnboardingAnswersRequest, OnboardingApplyResponse
from app.schemas.user import (
    ApiKeyIssueResponse,
    AuthResponse,
    LogoutRequest,
    RefreshRequest,
    SessionInfoResponse,
    UserLoginRequest,
    UserRegisterRequest,
    UserResponse,
)
from app.schemas.user_preference import (
    UserPreferenceResponse,
    UserPreferenceUpdateRequest,
    build_user_preference_response,
)
from app.services.onboarding_service import OnboardingService
from app.services.session_service import AuthTokens, SessionService
from app.services.user_preference_service import UserPreferenceService
from app.services.user_service import UserService

router = APIRouter(prefix="/auth", tags=["auth"])


def _auth_response(user: User, tokens: AuthTokens) -> AuthResponse:
    return AuthResponse(
        access_token=tokens.access_token,
        refresh_token=tokens.refresh_token,
        expires_in=tokens.expires_in,
        refresh_expires_at=tokens.refresh_expires_at,
        user=UserResponse.model_validate(user),
    )


@router.post("/register", response_model=AuthResponse, status_code=status.HTTP_201_CREATED)
async def register(
    body: UserRegisterRequest,
    _rate_limit: None = Depends(enforce_register_rate_limit),
    user_service: UserService = Depends(get_user_service),
    session_service: SessionService = Depends(get_session_service),
    preference_service: UserPreferenceService = Depends(get_user_preference_service),
) -> AuthResponse:
    user = await user_service.register_account(
        email=body.email,
        password=body.password,
        full_name=body.full_name,
        company=body.company,
        job_title=body.job_title,
        terms_version=body.terms_version,
    )
    await preference_service.ensure_default_policy(user.id)
    tokens = await session_service.create_session(user_id=user.id, email=user.email)
    return _auth_response(user, tokens)


@router.post("/login", response_model=AuthResponse)
async def login(
    body: UserLoginRequest,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    user_service: UserService = Depends(get_user_service),
    session_service: SessionService = Depends(get_session_service),
    preference_service: UserPreferenceService = Depends(get_user_preference_service),
) -> AuthResponse:
    user = await user_service.login(email=body.email, password=body.password)
    await preference_service.ensure_default_policy(user.id)
    tokens = await session_service.create_session(user_id=user.id, email=user.email)
    return _auth_response(user, tokens)


@router.post("/refresh", response_model=AuthResponse)
async def refresh_session(
    body: RefreshRequest,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    user_service: UserService = Depends(get_user_service),
    session_service: SessionService = Depends(get_session_service),
) -> AuthResponse:
    user_id = await session_service.resolve_refresh_user_id(body.refresh_token)
    if user_id is None:
        raise UnauthorizedError("Session expired or invalid. Please sign in again.")

    user = await user_service.get_by_id(str(user_id))
    if user is None or not user.is_active:
        raise UnauthorizedError("Session expired or invalid. Please sign in again.")

    tokens = await session_service.refresh_session(body.refresh_token, email=user.email)
    return _auth_response(user, tokens)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    body: LogoutRequest,
    request: Request,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    session_service: SessionService = Depends(get_session_service),
) -> None:
    session_id: str | None = None
    auth_header = request.headers.get("authorization", "")
    if auth_header.lower().startswith("bearer "):
        token = auth_header[7:].strip()
        try:
            payload = decode_access_token(token)
            session_id = payload.get("sid")
        except Exception:
            session_id = None

    await session_service.logout(session_id=session_id, refresh_token=body.refresh_token)


@router.get("/session", response_model=SessionInfoResponse)
async def get_session_info(
    request: Request,
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    current_user: User = Depends(get_current_user),
    session_service: SessionService = Depends(get_session_service),
) -> SessionInfoResponse:
    auth_header = request.headers.get("authorization", "")
    token = auth_header[7:].strip() if auth_header.lower().startswith("bearer ") else ""
    payload = decode_access_token(token)
    session_id = payload["sid"]
    record = await session_service.get_session(session_id)
    if record is None:
        raise UnauthorizedError("Session expired or invalid. Please sign in again.")

    return SessionInfoResponse(
        session_id=session_id,
        expires_in=session_service.access_token_remaining_seconds(int(payload["exp"])),
        refresh_expires_at=record.refresh_expires_at,
    )


users_router = APIRouter(prefix="/users", tags=["users"])


@users_router.get("/me", response_model=UserResponse)
async def get_current_user_profile(
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    current_user: User = Depends(get_current_user),
) -> UserResponse:
    return UserResponse.model_validate(current_user)


@users_router.get("/me/preferences", response_model=UserPreferenceResponse)
async def get_current_user_preferences(
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    current_user: User = Depends(get_current_user),
    preference_service: UserPreferenceService = Depends(get_user_preference_service),
) -> UserPreferenceResponse:
    preference = await preference_service.get_or_create(current_user.id)
    return build_user_preference_response(preference)


@users_router.patch("/me/preferences", response_model=UserPreferenceResponse)
async def update_current_user_preferences(
    body: UserPreferenceUpdateRequest,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    preference_service: UserPreferenceService = Depends(get_user_preference_service),
) -> UserPreferenceResponse:
    preference = await preference_service.update(current_user.id, body)
    return build_user_preference_response(preference)


@users_router.post("/me/onboarding", response_model=OnboardingApplyResponse)
async def apply_onboarding_answers(
    body: OnboardingAnswersRequest,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    onboarding_service: OnboardingService = Depends(get_onboarding_service),
) -> OnboardingApplyResponse:
    return await onboarding_service.apply_answers(current_user.id, body)


@users_router.get("/{user_id}", response_model=UserResponse)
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


@users_router.post(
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
