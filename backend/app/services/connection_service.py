from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select

from app.config import settings
from app.core.connector_catalog import CONNECTOR_CATALOG, get_connector
from app.core.enums import ConnectionStatus, ConnectorAvailability
from app.core.exceptions import NotFoundError, ValidationError
from app.core.logging import bind_context, get_logger
from app.db.models.user_connection import UserConnection
from app.repositories.connection_repository import ConnectionRepository
from app.repositories.pairing_repository import PairingRepository
from app.schemas.connection import (
    BridgeRegisterRequest,
    ConnectStartResponse,
    ConnectionDetailResponse,
    ConnectionListResponse,
    ConnectionState,
    ConnectorInfo,
    ConnectorWithState,
    PairExchangeRequest,
    PairExchangeResponse,
    PairStartResponse,
)

logger = get_logger(__name__)

PAIRING_CODE_TTL_MINUTES = 15


class ConnectionService:
    def __init__(
        self,
        connection_repository: ConnectionRepository,
        pairing_repository: PairingRepository,
    ) -> None:
        self._connections = connection_repository
        self._pairing = pairing_repository

    # ── Connector catalog ───────────────────────────────────────────────────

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

    # ── Pairing flow (prod: device-flow code) ───────────────────────────────

    async def start_pair(self, user_id: UUID, connector_slug: str) -> PairStartResponse:
        """UI calls this. Returns a short 8-char code to show the user."""
        self._require_available_connector(connector_slug)
        code = await self._pairing.create(user_id=user_id, connector_slug=connector_slug)

        bind_context(user_id=str(user_id))
        logger.info(
            "connection.pair_started",
            user_id=str(user_id),
            connector_slug=connector_slug,
        )
        api_base = settings.api_base_url.rstrip("/")
        code_str = code.code
        return PairStartResponse(
            pairing_code=code_str,
            expires_in_seconds=PAIRING_CODE_TTL_MINUTES * 60,
            connector_slug=connector_slug,
            api_url=api_base,
            local_pair_url=(
                f"http://127.0.0.1:3737/pair?code={code_str}&api={api_base}"
            ),
            deep_link_url=f"prism-bridge://pair?code={code_str}&api={api_base}",
            download_url=f"{api_base}/api/v1/connections/bridge/download",
            bootstrap_sh_url=(
                f"{api_base}/api/v1/connections/bridge/bootstrap.sh"
                f"?code={code_str}&api={api_base}"
            ),
            bootstrap_bat_url=(
                f"{api_base}/api/v1/connections/bridge/bootstrap.bat"
                f"?code={code_str}&api={api_base}"
            ),
            bootstrap_command_url=(
                f"{api_base}/api/v1/connections/bridge/bootstrap.command"
                f"?code={code_str}&api={api_base}"
            ),
        )

    async def exchange_pair(self, body: PairExchangeRequest) -> PairExchangeResponse:
        """Bridge calls this with the code to get a device token + MCP config."""
        code = await self._pairing.get_by_code(body.pairing_code)
        now = datetime.now(UTC)

        if code is None:
            raise ValidationError("Pairing code is invalid or expired")

        if code.connector_slug != body.connector_slug:
            raise ValidationError("Connector slug does not match pairing code")

        # Idempotent retry (React Strict Mode / double-click fires exchange twice)
        if code.used:
            if code.device_token and code.expires_at > now:
                logger.info(
                    "connection.pair_exchange_idempotent",
                    user_id=str(code.user_id),
                    connector_slug=code.connector_slug,
                )
                return self._pair_exchange_response(code.device_token)
            raise ValidationError("Pairing code is invalid or expired")

        if code.expires_at <= now:
            raise ValidationError("Pairing code is invalid or expired")

        device_token = ConnectionRepository.generate_device_token()
        await self._pairing.mark_used(code, device_token)

        # Upsert connection in pending state — Bridge register completes connect
        await self._connections.upsert_for_user(
            user_id=code.user_id,
            connector_slug=code.connector_slug,
            status=ConnectionStatus.PENDING,
            device_token=device_token,
            device_name=body.device_name,
            error_message=None,
            connected_at=None,
            last_seen_at=None,
        )

        logger.info(
            "connection.pair_exchanged",
            user_id=str(code.user_id),
            connector_slug=code.connector_slug,
            device_name=body.device_name,
        )

        return self._pair_exchange_response(device_token)

    @staticmethod
    def _pair_exchange_response(device_token: str) -> PairExchangeResponse:
        api_base = settings.api_base_url.rstrip("/")
        return PairExchangeResponse(
            device_token=device_token,
            api_url=api_base,
            mcp_config={
                "mcpServers": {
                    "prism": {
                        "url": f"{api_base}/mcp",
                        "headers": {"X-Prism-Token": device_token},
                    }
                }
            },
        )

    # ── Legacy start_connect (kept for CLI v0 / tests) ──────────────────────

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

        api_base = settings.api_base_url.rstrip("/")
        return ConnectStartResponse(
            connector_slug=connector_slug,
            status=ConnectionStatus.PENDING,
            device_token=device_token,
            bridge_url=f"{api_base}/api/v1/connections/bridge/download?token={device_token}",
            mcp_config_hint={
                "server": "prism",
                "url": f"{api_base}/mcp",
            },
        )

    # ── Disconnect ──────────────────────────────────────────────────────────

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

    # ── Bridge register / heartbeat (called by Bridge CLI) ──────────────────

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

        index_requests = await self._pending_remote_index_requests(connection.user_id)

        state = self._to_state(connection)
        if state is not None:
            state.index_requests = index_requests
            state.project_id = connection.active_project_id
        return state  # type: ignore[return-value]

    async def _pending_remote_index_requests(self, user_id: UUID) -> list[dict]:
        from app.core.enums import IndexStatus
        from app.db.models.project import Project

        stmt = select(Project).where(
            Project.user_id == user_id,
            Project.index_status == IndexStatus.INDEXING_FAST,
        )
        result = await self._connections.session.execute(stmt)
        projects = result.scalars().all()

        requests: list[dict] = []
        for project in projects:
            stack = project.stack_json or {}
            if not stack.get("pending_remote_scan"):
                continue
            requests.append(
                {
                    "project_id": str(project.id),
                    "host_root": project.host_root_path or project.root_path,
                    "deep": bool(stack.get("pending_remote_deep")),
                }
            )
        return requests

    # ── Bridge status (F20.5) ───────────────────────────────────────────────

    async def get_bridge_status(self, user_id: UUID) -> dict:
        connection = await self._connections.get_by_slug_for_user(user_id, "cursor")
        if connection is None:
            return {"connected": False}
        return {
            "connected": connection.status == ConnectionStatus.CONNECTED,
            "device_name": connection.device_name,
            "last_seen_at": connection.last_seen_at.isoformat() if connection.last_seen_at else None,
        }

    # ── Private helpers ─────────────────────────────────────────────────────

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
