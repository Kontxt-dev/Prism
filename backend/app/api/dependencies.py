from collections.abc import AsyncGenerator

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

import jwt

from app.core.exceptions import ForbiddenError, UnauthorizedError
from app.core.logging import bind_context
from app.core.security import API_KEY_PREFIX, decode_access_token
from app.db.models.user import User
from app.db.session import get_db_session
from app.repositories.connection_repository import ConnectionRepository
from app.repositories.feedback_repository import FeedbackRepository
from app.repositories.pairing_repository import PairingRepository
from app.repositories.preference_audit_repository import PreferenceAuditRepository
from app.repositories.project_preference_repository import ProjectPreferenceRepository
from app.repositories.project_repository import ProjectRepository
from app.repositories.prompt_node_repository import PromptNodeRepository
from app.repositories.prompt_run_repository import PromptRunRepository
from app.repositories.task_repository import TaskRepository
from app.repositories.user_preference_repository import UserPreferenceRepository
from app.repositories.user_repository import UserRepository
from app.services.connection_service import ConnectionService
from app.services.context_assembler import ContextAssembler
from app.services.onboarding_service import OnboardingService
from app.services.preference_learning_service import PreferenceLearningService
from app.services.preference_policy_service import PreferencePolicyService
from app.services.project_preference_service import ProjectPreferenceService
from app.services.prompt_run_service import PromptRunService
from app.services.rate_limit_service import RateLimitService, get_rate_limit_policy, get_rate_limit_service
from app.services.session_service import SessionService, get_session_service
from app.services.task_service import TaskService
from app.services.user_preference_service import UserPreferenceService
from app.services.user_service import UserService

_bearer_scheme = HTTPBearer(auto_error=False)


async def enforce_register_rate_limit(
    request: Request,
    rate_limiter: RateLimitService = Depends(get_rate_limit_service),
) -> None:
    await rate_limiter.enforce(request, get_rate_limit_policy("register"))


async def enforce_auth_read_rate_limit(
    request: Request,
    rate_limiter: RateLimitService = Depends(get_rate_limit_service),
) -> None:
    await rate_limiter.enforce(request, get_rate_limit_policy("auth_read"))


async def enforce_auth_write_rate_limit(
    request: Request,
    rate_limiter: RateLimitService = Depends(get_rate_limit_service),
) -> None:
    await rate_limiter.enforce(request, get_rate_limit_policy("auth_write"))


async def enforce_task_create_rate_limit(
    request: Request,
    rate_limiter: RateLimitService = Depends(get_rate_limit_service),
) -> None:
    await rate_limiter.enforce(request, get_rate_limit_policy("task_create"))


async def enforce_llm_rate_limit(
    request: Request,
    rate_limiter: RateLimitService = Depends(get_rate_limit_service),
) -> None:
    await rate_limiter.enforce(request, get_rate_limit_policy("llm_heavy"))


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async for session in get_db_session():
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


def get_connection_repository(session: AsyncSession = Depends(get_db)) -> ConnectionRepository:
    return ConnectionRepository(session)


def get_pairing_repository(session: AsyncSession = Depends(get_db)) -> PairingRepository:
    return PairingRepository(session)


def get_connection_service(
    connection_repository: ConnectionRepository = Depends(get_connection_repository),
    pairing_repository: PairingRepository = Depends(get_pairing_repository),
) -> ConnectionService:
    return ConnectionService(connection_repository, pairing_repository)


def get_user_repository(session: AsyncSession = Depends(get_db)) -> UserRepository:
    return UserRepository(session)


def get_user_service(
    user_repository: UserRepository = Depends(get_user_repository),
) -> UserService:
    return UserService(user_repository)


def get_user_preference_repository(
    session: AsyncSession = Depends(get_db),
) -> UserPreferenceRepository:
    return UserPreferenceRepository(session)


def get_preference_audit_repository(
    session: AsyncSession = Depends(get_db),
) -> PreferenceAuditRepository:
    return PreferenceAuditRepository(session)


def get_user_preference_service(
    preference_repository: UserPreferenceRepository = Depends(get_user_preference_repository),
    audit_repository: PreferenceAuditRepository = Depends(get_preference_audit_repository),
) -> UserPreferenceService:
    return UserPreferenceService(preference_repository, audit_repository)


def get_onboarding_service(
    preference_service: UserPreferenceService = Depends(get_user_preference_service),
) -> OnboardingService:
    return OnboardingService(preference_service)


def get_project_repository(session: AsyncSession = Depends(get_db)) -> ProjectRepository:
    return ProjectRepository(session)


def get_project_preference_repository(
    session: AsyncSession = Depends(get_db),
) -> ProjectPreferenceRepository:
    return ProjectPreferenceRepository(session)


def get_prompt_run_repository(session: AsyncSession = Depends(get_db)) -> PromptRunRepository:
    return PromptRunRepository(session)


def get_prompt_node_repository(session: AsyncSession = Depends(get_db)) -> PromptNodeRepository:
    return PromptNodeRepository(session)


def get_context_assembler(
    preference_service: UserPreferenceService = Depends(get_user_preference_service),
    project_repository: ProjectRepository = Depends(get_project_repository),
    project_preference_repository: ProjectPreferenceRepository = Depends(get_project_preference_repository),
    prompt_run_repository: PromptRunRepository = Depends(get_prompt_run_repository),
) -> ContextAssembler:
    return ContextAssembler(
        preference_service,
        project_repository,
        project_preference_repository,
        prompt_run_repository,
    )


def get_preference_policy_service(
    preference_service: UserPreferenceService = Depends(get_user_preference_service),
    project_repository: ProjectRepository = Depends(get_project_repository),
    project_preference_repository: ProjectPreferenceRepository = Depends(get_project_preference_repository),
    audit_repository: PreferenceAuditRepository = Depends(get_preference_audit_repository),
) -> PreferencePolicyService:
    return PreferencePolicyService(
        preference_service,
        project_repository,
        project_preference_repository,
        audit_repository,
    )


def get_project_preference_service(
    project_repository: ProjectRepository = Depends(get_project_repository),
    project_preference_repository: ProjectPreferenceRepository = Depends(get_project_preference_repository),
    preference_service: UserPreferenceService = Depends(get_user_preference_service),
) -> ProjectPreferenceService:
    return ProjectPreferenceService(project_repository, project_preference_repository, preference_service)


def get_task_repository(session: AsyncSession = Depends(get_db)) -> TaskRepository:
    return TaskRepository(session)


def get_task_service(
    task_repository: TaskRepository = Depends(get_task_repository),
    project_repository: ProjectRepository = Depends(get_project_repository),
) -> TaskService:
    return TaskService(task_repository, project_repository)


def get_prompt_run_service(
    task_repository: TaskRepository = Depends(get_task_repository),
    prompt_run_repository: PromptRunRepository = Depends(get_prompt_run_repository),
    prompt_node_repository: PromptNodeRepository = Depends(get_prompt_node_repository),
    context_assembler: ContextAssembler = Depends(get_context_assembler),
    preference_service: UserPreferenceService = Depends(get_user_preference_service),
) -> PromptRunService:
    return PromptRunService(
        task_repository,
        prompt_run_repository,
        prompt_node_repository,
        context_assembler,
        preference_service,
    )


def get_feedback_repository(session: AsyncSession = Depends(get_db)) -> FeedbackRepository:
    return FeedbackRepository(session)


def get_preference_learning_service(
    preference_service: UserPreferenceService = Depends(get_user_preference_service),
    feedback_repository: FeedbackRepository = Depends(get_feedback_repository),
) -> PreferenceLearningService:
    return PreferenceLearningService(preference_service, feedback_repository)


async def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    user_service: UserService = Depends(get_user_service),
    session_service: SessionService = Depends(get_session_service),
) -> User:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise UnauthorizedError()

    token = credentials.credentials
    user: User | None = None

    if token.startswith(API_KEY_PREFIX):
        user = await user_service.authenticate_by_api_key(token)
    else:
        try:
            payload = decode_access_token(token)
            session_id = payload.get("sid")
            if not session_id or await session_service.get_session(session_id) is None:
                raise UnauthorizedError("Session expired or invalid. Please sign in again.")
            user = await user_service.get_by_id(payload["sub"])
        except jwt.ExpiredSignatureError:
            raise UnauthorizedError("Session expired. Please sign in again.") from None
        except jwt.PyJWTError:
            raise UnauthorizedError() from None

    if user is None:
        raise UnauthorizedError()

    if not user.is_active:
        raise ForbiddenError("Account is inactive")

    request.state.user = user
    request.state.user_id = str(user.id)
    bind_context(user_id=str(user.id))

    return user
