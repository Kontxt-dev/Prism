from uuid import UUID

from fastapi import APIRouter, Depends, Query, status

from app.api.dependencies import (
    enforce_auth_read_rate_limit,
    enforce_auth_write_rate_limit,
    get_current_user,
    get_onboarding_service,
    get_preference_policy_service,
    get_user_preference_service,
)
from app.core.enums import PreferencePresetId
from app.db.models.user import User
from app.schemas.user_preference import (
    LearningSettingsUpdateRequest,
    PolicyPreviewResponse,
    PreferenceAuditEntryResponse,
    PreferencePresetResponse,
    UserPreferenceResponse,
    UserPreferenceUpdateRequest,
    build_user_preference_response,
)
from app.services.onboarding_service import OnboardingService
from app.services.preference_policy_service import PreferencePolicyService
from app.services.user_preference_service import UserPreferenceService

preferences_router = APIRouter(prefix="/users/me", tags=["preferences"])


@preferences_router.get("/policy-preview", response_model=PolicyPreviewResponse)
async def get_policy_preview(
    project_id: UUID | None = Query(default=None),
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    current_user: User = Depends(get_current_user),
    policy_service: PreferencePolicyService = Depends(get_preference_policy_service),
) -> PolicyPreviewResponse:
    return await policy_service.get_policy_preview(current_user.id, project_id=project_id)


@preferences_router.get("/preferences", response_model=UserPreferenceResponse)
async def get_current_user_preferences(
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    current_user: User = Depends(get_current_user),
    preference_service: UserPreferenceService = Depends(get_user_preference_service),
) -> UserPreferenceResponse:
    preference = await preference_service.get_or_create(current_user.id)
    return build_user_preference_response(preference)


@preferences_router.patch("/preferences", response_model=UserPreferenceResponse)
async def update_current_user_preferences(
    body: UserPreferenceUpdateRequest,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    preference_service: UserPreferenceService = Depends(get_user_preference_service),
) -> UserPreferenceResponse:
    preference = await preference_service.update(current_user.id, body)
    return build_user_preference_response(preference)


@preferences_router.patch("/preferences/learning-settings", response_model=UserPreferenceResponse)
async def update_learning_settings(
    body: LearningSettingsUpdateRequest,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    preference_service: UserPreferenceService = Depends(get_user_preference_service),
) -> UserPreferenceResponse:
    preference = await preference_service.update(
        current_user.id,
        UserPreferenceUpdateRequest(auto_learn_preferences=body.auto_learn_preferences),
    )
    return build_user_preference_response(preference)


@preferences_router.post("/preferences/reset-learned", response_model=UserPreferenceResponse)
async def reset_learned_preferences(
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    preference_service: UserPreferenceService = Depends(get_user_preference_service),
) -> UserPreferenceResponse:
    preference = await preference_service.reset_learned_preferences(current_user.id)
    return build_user_preference_response(preference)


@preferences_router.post("/preferences/reset-defaults", response_model=UserPreferenceResponse)
async def reset_preferences_to_defaults(
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    preference_service: UserPreferenceService = Depends(get_user_preference_service),
) -> UserPreferenceResponse:
    preference = await preference_service.reset_to_safe_defaults(current_user.id)
    return build_user_preference_response(preference)


@preferences_router.get("/preferences/presets", response_model=list[PreferencePresetResponse])
async def list_preference_presets(
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    current_user: User = Depends(get_current_user),
    policy_service: PreferencePolicyService = Depends(get_preference_policy_service),
) -> list[PreferencePresetResponse]:
    _ = current_user
    return await policy_service.list_presets()


@preferences_router.post("/preferences/presets/{preset_id}", response_model=UserPreferenceResponse)
async def apply_preference_preset(
    preset_id: PreferencePresetId,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    policy_service: PreferencePolicyService = Depends(get_preference_policy_service),
) -> UserPreferenceResponse:
    return await policy_service.apply_preset(current_user.id, preset_id)


@preferences_router.get("/preferences/audit", response_model=list[PreferenceAuditEntryResponse])
async def list_preference_audit_log(
    limit: int = Query(default=50, ge=1, le=100),
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    current_user: User = Depends(get_current_user),
    policy_service: PreferencePolicyService = Depends(get_preference_policy_service),
) -> list[PreferenceAuditEntryResponse]:
    entries = await policy_service.list_audit_log(current_user.id, limit=limit)
    return [
        PreferenceAuditEntryResponse(
            id=entry.id,
            source=entry.source,
            changed_fields=entry.changed_fields,
            project_id=entry.project_id,
            created_at=entry.created_at,
        )
        for entry in entries
    ]


@preferences_router.post("/onboarding/skip", status_code=status.HTTP_204_NO_CONTENT)
async def skip_onboarding(
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    onboarding_service: OnboardingService = Depends(get_onboarding_service),
) -> None:
    await onboarding_service.skip_onboarding(current_user.id)
