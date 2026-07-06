from datetime import UTC, datetime
from uuid import UUID

from app.config import settings
from app.core.connector_catalog import CONNECTOR_CATALOG, get_connector
from app.core.enums import ConnectionStatus, ConnectorAvailability
from app.core.exceptions import NotFoundError, ValidationError
from app.core.logging import bind_context, get_logger
from app.db.models.user_connection import UserConnection
from app.repositories.connection_repository import ConnectionRepository
from app.schemas.connection import (
    BridgeRegisterRequest,
    ConnectStartResponse,
    ConnectionDetailResponse,
    ConnectionListResponse,
    ConnectionState,
    ConnectorInfo,
    ConnectorWithState,
)

logger = get_logger(__name__)


class ConnectionService:
    def __init__(self, connection_repository: ConnectionRepository) -> None:
        self._connections = connection_repository

    async def list_connectors(self, user_id: UUID) -> ConnectionListResponse:
        user_connections = await self._connections.list_for_user(user_id)
        by_slug = {conn.connector_slug: conn for conn in user_connections}

        connectors: list[ConnectorWithState] = []
        connected_count = 0

        for definition in CONNECTOR_CATALOG:
            connection = by_slug.get(definition.slug)
            state = self._to_state(connection) if connection else None
            if state and state.status == ConnectionStatus.CONNECTED:
                connected_count += 1

            connectors.append(
                ConnectorWithState(
                    connector=ConnectorInfo(
                        slug=definition.slug,
                        name=definition.name,
                        description=definition.description,
                        category=definition.category,
                        availability=definition.availability,
                        requires_bridge=definition.requires_bridge,
                    ),
                    connection=state,
                )
            )

        return ConnectionListResponse(connectors=connectors, connected_count=connected_count)

    async def get_connection(self, user_id: UUID, connector_slug: str) -> ConnectionDetailResponse:
        definition = self._require_available_connector(connector_slug)
        connection = await self._connections.get_by_slug_for_user(user_id, connector_slug)

        return ConnectionDetailResponse(
            connector=ConnectorInfo(
                slug=definition.slug,
                name=definition.name,
                description=definition.description,
                category=definition.category,
                availability=definition.availability,
                requires_bridge=definition.requires_bridge,
            ),
            connection=self._to_state(connection) if connection else None,
        )

    async def start_connect(self, user_id: UUID, connector_slug: str) -> ConnectStartResponse:
        definition = self._require_available_connector(connector_slug)
        if definition.availability != ConnectorAvailability.AVAILABLE:
            raise ValidationError(f"{definition.name} is not available yet")

        device_token = ConnectionRepository.generate_device_token()
        now = datetime.now(UTC)

        await self._connections.upsert_for_user(
            user_id=user_id,
            connector_slug=connector_slug,
            status=ConnectionStatus.PENDING,
            device_token=device_token,
            error_message=None,
            connected_at=None,
            last_seen_at=None,
        )

        bind_context(user_id=str(user_id))
        logger.info(
            "connection.connect_started",
            user_id=str(user_id),
            connector_slug=connector_slug,
        )

        bridge_base = settings.bridge_download_url.rstrip("/")
        return ConnectStartResponse(
            connector_slug=connector_slug,
            status=ConnectionStatus.PENDING,
            device_token=device_token,
            bridge_url=f"{bridge_base}?token={device_token}",
            mcp_config_hint={
                "server": "prism",
                "url": settings.mcp_server_url,
            },
        )

    async def disconnect(self, user_id: UUID, connector_slug: str) -> ConnectionDetailResponse:
        self._require_available_connector(connector_slug)
        connection = await self._connections.get_by_slug_for_user(user_id, connector_slug)
        if connection is None:
            raise NotFoundError("Connection", connector_slug)

        connection.status = ConnectionStatus.DISCONNECTED
        connection.device_token = None
        connection.device_name = None
        connection.connected_at = None
        connection.last_seen_at = None
        connection.error_message = None

        await self._connections.session.flush()

        bind_context(user_id=str(user_id))
        logger.info(
            "connection.disconnected",
            user_id=str(user_id),
            connector_slug=connector_slug,
        )

        return await self.get_connection(user_id, connector_slug)

    async def register_bridge(self, body: BridgeRegisterRequest) -> ConnectionDetailResponse:
        connection = await self._connections.get_by_device_token(body.device_token)
        if connection is None:
            raise NotFoundError("Connection", "device_token")

        if connection.connector_slug != body.connector_slug:
            raise ValidationError("Connector slug does not match pairing token")

        now = datetime.now(UTC)
        connection.status = ConnectionStatus.CONNECTED
        connection.device_name = body.device_name
        connection.connected_at = connection.connected_at or now
        connection.last_seen_at = now
        connection.error_message = None

        await self._connections.session.flush()

        logger.info(
            "connection.bridge_registered",
            user_id=str(connection.user_id),
            connector_slug=connection.connector_slug,
            device_name=body.device_name,
        )

        return await self.get_connection(connection.user_id, connection.connector_slug)

    async def heartbeat_bridge(self, device_token: str) -> ConnectionState:
        connection = await self._connections.get_by_device_token(device_token)
        if connection is None:
            raise NotFoundError("Connection", "device_token")

        now = datetime.now(UTC)
        connection.last_seen_at = now
        if connection.status == ConnectionStatus.PENDING:
            connection.status = ConnectionStatus.CONNECTED
            connection.connected_at = connection.connected_at or now

        await self._connections.session.flush()
        return self._to_state(connection)

    def _require_available_connector(self, connector_slug: str):
        definition = get_connector(connector_slug)
        if definition is None:
            raise NotFoundError("Connector", connector_slug)
        return definition

    @staticmethod
    def _to_state(connection: UserConnection | None) -> ConnectionState | None:
        if connection is None:
            return None
        return ConnectionState(
            connector_slug=connection.connector_slug,
            status=ConnectionStatus(connection.status),
            device_name=connection.device_name,
            last_seen_at=connection.last_seen_at,
            connected_at=connection.connected_at,
            error_message=connection.error_message,
        )
