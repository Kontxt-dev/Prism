from __future__ import annotations

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.api.dependencies import get_db, get_user_service
from app.core.exceptions import ForbiddenError, UnauthorizedError
from app.db.models.agent_device import AgentDevice
from app.db.models.extension_device import ExtensionDevice
from app.db.models.user import User
from app.infrastructure.qdrant_client import get_chat_memory_vector_store
from app.intelligence.dependencies import get_intelligence_repository
from app.intelligence.repository import IntelligenceRepository
from app.intelligence.services import QueryService
from app.repositories.agent_device_repository import AgentDeviceRepository
from app.repositories.chatbot_session_repository import ChatbotSessionRepository
from app.repositories.chat_repository import ChatConversationRepository, ChatMessageRepository
from app.repositories.extension_device_repository import ExtensionDeviceRepository
from app.repositories.oauth_connection_repository import OAuthConnectionRepository
from app.repositories.project_repository import ProjectRepository
from app.services.agent_device_service import AgentDeviceService
from app.services.chat_memory_service import ChatMemoryService
from app.services.chat_service import ChatService
from app.services.connector_service import ConnectorService
from app.services.extension_device_service import ExtensionDeviceService
from app.services.github_service import GitHubService
from app.services.gpt_integration_service import GPTIntegrationService
from app.services.project_service import ProjectService
from app.services.user_service import UserService
from app.work.adapters.elasticsearch.service import ElasticsearchService
from app.work.adapters.jira.service import JiraService
from app.work.adapters.notion.service import NotionService
from app.work.adapters.splunk.service import SplunkService
from sqlalchemy.ext.asyncio import AsyncSession

_device_bearer = HTTPBearer(auto_error=False)


def get_project_repository(session: AsyncSession = Depends(get_db)) -> ProjectRepository:
    return ProjectRepository(session)


def get_agent_device_repository(session: AsyncSession = Depends(get_db)) -> AgentDeviceRepository:
    return AgentDeviceRepository(session)


def get_oauth_connection_repository(session: AsyncSession = Depends(get_db)) -> OAuthConnectionRepository:
    return OAuthConnectionRepository(session)


def get_github_service(
    oauth_repository: OAuthConnectionRepository = Depends(get_oauth_connection_repository),
    project_repository: ProjectRepository = Depends(get_project_repository),
) -> GitHubService:
    return GitHubService(oauth_repository, project_repository)


def get_extension_device_repository(
    session: AsyncSession = Depends(get_db),
) -> ExtensionDeviceRepository:
    return ExtensionDeviceRepository(session)


def get_extension_device_service(
    device_repository: ExtensionDeviceRepository = Depends(get_extension_device_repository),
) -> ExtensionDeviceService:
    return ExtensionDeviceService(device_repository)


def get_jira_service(
    oauth_repository: OAuthConnectionRepository = Depends(get_oauth_connection_repository),
) -> JiraService:
    return JiraService(oauth_repository)


def get_notion_service(
    oauth_repository: OAuthConnectionRepository = Depends(get_oauth_connection_repository),
) -> NotionService:
    return NotionService(oauth_repository)


def get_linear_service(
    oauth_repository: OAuthConnectionRepository = Depends(get_oauth_connection_repository),
):
    from app.work.adapters.linear.service import LinearService

    return LinearService(oauth_repository)


def get_elasticsearch_service(
    oauth_repository: OAuthConnectionRepository = Depends(get_oauth_connection_repository),
) -> ElasticsearchService:
    return ElasticsearchService(oauth_repository)


def get_splunk_service(
    oauth_repository: OAuthConnectionRepository = Depends(get_oauth_connection_repository),
) -> SplunkService:
    return SplunkService(oauth_repository)


def get_grafana_service(
    oauth_repository: OAuthConnectionRepository = Depends(get_oauth_connection_repository),
):
    from app.services.grafana_service import GrafanaService

    return GrafanaService(oauth_repository)


def get_connector_service(
    github_service: GitHubService = Depends(get_github_service),
    jira_service: JiraService = Depends(get_jira_service),
    notion_service: NotionService = Depends(get_notion_service),
    linear_service=Depends(get_linear_service),
    elasticsearch_service: ElasticsearchService = Depends(get_elasticsearch_service),
    splunk_service: SplunkService = Depends(get_splunk_service),
    grafana_service=Depends(get_grafana_service),
    project_repository: ProjectRepository = Depends(get_project_repository),
    extension_device_repository: ExtensionDeviceRepository = Depends(get_extension_device_repository),
) -> ConnectorService:
    return ConnectorService(
        github_service=github_service,
        jira_service=jira_service,
        notion_service=notion_service,
        linear_service=linear_service,
        elasticsearch_service=elasticsearch_service,
        splunk_service=splunk_service,
        grafana_service=grafana_service,
        project_repository=project_repository,
        extension_device_repository=extension_device_repository,
    )


def get_project_service(
    project_repository: ProjectRepository = Depends(get_project_repository),
) -> ProjectService:
    return ProjectService(project_repository)


def get_agent_device_service(
    device_repository: AgentDeviceRepository = Depends(get_agent_device_repository),
) -> AgentDeviceService:
    return AgentDeviceService(device_repository)


def get_query_service(
    repository: IntelligenceRepository = Depends(get_intelligence_repository),
) -> QueryService:
    return QueryService(repository)


def get_chatbot_session_repository(
    session: AsyncSession = Depends(get_db),
) -> ChatbotSessionRepository:
    return ChatbotSessionRepository(session)


def get_chat_memory_service(
    session: AsyncSession = Depends(get_db),
) -> ChatMemoryService:
    return ChatMemoryService(get_chat_memory_vector_store(), db=session)


def get_gpt_integration_service(
    session: AsyncSession = Depends(get_db),
    project_repository: ProjectRepository = Depends(get_project_repository),
    session_repository: ChatbotSessionRepository = Depends(get_chatbot_session_repository),
    query_service: QueryService = Depends(get_query_service),
    memory_service: ChatMemoryService = Depends(get_chat_memory_service),
) -> GPTIntegrationService:
    from app.context.assembler import ContextAssembler

    assembler = ContextAssembler(
        query_service=query_service,
        memory_service=memory_service,
        work_recall_factory=lambda s: __import__(
            "app.work.recall.service", fromlist=["WorkRecallService"]
        ).WorkRecallService(s),
    )
    return GPTIntegrationService(
        project_repository=project_repository,
        session_repository=session_repository,
        query_service=query_service,
        memory_service=memory_service,
        assembler=assembler,
        db_session=session,
    )


def get_chat_conversation_repository(
    session: AsyncSession = Depends(get_db),
) -> ChatConversationRepository:
    return ChatConversationRepository(session)


def get_chat_message_repository(
    session: AsyncSession = Depends(get_db),
) -> ChatMessageRepository:
    return ChatMessageRepository(session)


def get_chat_service(
    session: AsyncSession = Depends(get_db),
    project_repository: ProjectRepository = Depends(get_project_repository),
    conversation_repository: ChatConversationRepository = Depends(get_chat_conversation_repository),
    message_repository: ChatMessageRepository = Depends(get_chat_message_repository),
    query_service: QueryService = Depends(get_query_service),
    memory_service: ChatMemoryService = Depends(get_chat_memory_service),
) -> ChatService:
    from app.context.assembler import ContextAssembler

    assembler = ContextAssembler(
        query_service=query_service,
        memory_service=memory_service,
        work_recall_factory=lambda s: __import__(
            "app.work.recall.service", fromlist=["WorkRecallService"]
        ).WorkRecallService(s),
    )
    return ChatService(
        conversations=conversation_repository,
        messages=message_repository,
        projects=project_repository,
        assembler=assembler,
        db_session=session,
    )


async def get_current_agent_device(
    credentials: HTTPAuthorizationCredentials | None = Depends(_device_bearer),
    device_service: AgentDeviceService = Depends(get_agent_device_service),
) -> AgentDevice:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise UnauthorizedError("Device token required")
    return await device_service.authenticate(credentials.credentials)


async def get_agent_user(
    device: AgentDevice = Depends(get_current_agent_device),
    user_service: UserService = Depends(get_user_service),
) -> User:
    user = await user_service.get_by_id(str(device.user_id))
    if user is None or not user.is_active:
        raise ForbiddenError("Device owner account is inactive")
    return user


async def get_current_extension_device(
    credentials: HTTPAuthorizationCredentials | None = Depends(_device_bearer),
    device_service: ExtensionDeviceService = Depends(get_extension_device_service),
) -> ExtensionDevice:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise UnauthorizedError("Device token required")
    return await device_service.authenticate(credentials.credentials)
