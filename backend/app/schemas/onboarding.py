from pydantic import BaseModel, Field

from app.core.enums import (
    CarefulnessLevel,
    ExistingCodeContext,
    OnboardingTaskType,
    ProjectConnectionChoice,
)
from app.schemas.scope_policy import ScopePolicy
from app.schemas.user_preference import UserPreferenceResponse


class OnboardingAnswersRequest(BaseModel):
    task_type: OnboardingTaskType
    existing_code: ExistingCodeContext
    carefulness: CarefulnessLevel = CarefulnessLevel.MINIMAL
    project_connection: ProjectConnectionChoice = ProjectConnectionChoice.SKIP


class OnboardingApplyResponse(BaseModel):
    preferences: UserPreferenceResponse
    scope_policy: ScopePolicy
