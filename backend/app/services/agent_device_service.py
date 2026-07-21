from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

from app.core.exceptions import NotFoundError, UnauthorizedError
from app.core.logging import get_logger
from app.core.security import extract_stored_prefix, hash_api_key, verify_api_key
from app.db.models.agent_device import AgentDevice
from app.repositories.agent_device_repository import AgentDeviceRepository
from app.services.pairing_service import PairingService

logger = get_logger(__name__)

AGENT_TOKEN_PREFIX = "prism_dev_"
ONLINE_THRESHOLD_SEC = 90


class AgentDeviceService:
    def __init__(
        self,
        device_repository: AgentDeviceRepository,
        pairing_service: PairingService | None = None,
    ) -> None:
        self._devices = device_repository
        self._pairing = pairing_service or PairingService()

    async def create_pairing_code(self, user_id: UUID) -> tuple[str, datetime]:
        return await self._pairing.create_pairing_code(user_id)

    async def claim_pairing_code(
        self,
        *,
        code: str,
        hostname: str,
        agent_version: str,
        system_info: dict | None,
    ) -> tuple[AgentDevice, str]:
        import secrets

        user_id = await self._pairing.consume_pairing_code(code)
        token = f"{AGENT_TOKEN_PREFIX}{secrets.token_urlsafe(32)}"
        prefix = extract_stored_prefix(token)
        display_name = hostname.strip() or "My Computer"

        existing = await self._devices.get_active_by_hostname_for_user(user_id, display_name)
        if existing is not None:
            existing.token_hash = hash_api_key(token)
            existing.token_prefix = prefix
            existing.name = display_name
            existing.agent_version = agent_version
            existing.system_json = system_info
            existing.host_info = display_name
            existing.last_seen_at = datetime.now(UTC)
            await self._devices.session.flush()
            logger.info(
                "agent.repaired_via_code",
                device_id=str(existing.id),
                user_id=str(user_id),
                hostname=display_name,
            )
            return existing, token

        device = AgentDevice(
            user_id=user_id,
            name=display_name,
            token_hash=hash_api_key(token),
            token_prefix=prefix,
            hostname=display_name,
            agent_version=agent_version,
            system_json=system_info,
            host_info=display_name,
            last_seen_at=datetime.now(UTC),
        )
        device = await self._devices.add(device)
        logger.info("agent.paired_via_code", device_id=str(device.id), user_id=str(user_id))
        return device, token

    async def pair_device(self, *, user_id: UUID, name: str, host_info: str | None) -> tuple[AgentDevice, str]:
        import secrets

        token = f"{AGENT_TOKEN_PREFIX}{secrets.token_urlsafe(32)}"
        prefix = extract_stored_prefix(token)
        device = AgentDevice(
            user_id=user_id,
            name=name.strip() or "Prism Agent",
            token_hash=hash_api_key(token),
            token_prefix=prefix,
            host_info=host_info,
            last_seen_at=datetime.now(UTC),
        )
        device = await self._devices.add(device)
        logger.info("agent.paired", device_id=str(device.id), user_id=str(user_id))
        return device, token

    async def authenticate(self, token: str) -> AgentDevice:
        if not token.startswith(AGENT_TOKEN_PREFIX):
            raise UnauthorizedError("Invalid device token")
        prefix = extract_stored_prefix(token)
        device = await self._devices.get_by_token_prefix(prefix)
        if device is None or not verify_api_key(token, device.token_hash):
            raise UnauthorizedError("Invalid device token")
        if not device.is_active:
            raise UnauthorizedError("Device is inactive")
        device.last_seen_at = datetime.now(UTC)
        await self._devices.session.flush()
        return device

    async def heartbeat(
        self,
        device: AgentDevice,
        *,
        system_info: dict | None,
        repos: list[dict] | None,
        agent_version: str | None,
    ) -> AgentDevice:
        device.last_seen_at = datetime.now(UTC)
        if system_info is not None:
            device.system_json = system_info
        if repos is not None:
            device.repos_json = repos
        if agent_version:
            device.agent_version = agent_version
        await self._devices.session.flush()
        return device

    async def list_for_user(self, user_id: UUID) -> list[AgentDevice]:
        return await self._devices.list_for_user(user_id)

    async def get_for_user(self, user_id: UUID, device_id: UUID) -> AgentDevice:
        device = await self._devices.get_by_id_for_user(device_id, user_id)
        if device is None:
            raise NotFoundError("AgentDevice", str(device_id))
        return device

    async def revoke_device(self, user_id: UUID, device_id: UUID) -> None:
        device = await self.get_for_user(user_id, device_id)
        device.is_active = False
        await self._devices.session.flush()

    async def queue_index_command(
        self,
        *,
        device_id: UUID,
        project_id: UUID,
        root_path: str,
    ) -> None:
        await self._pairing.set_device_command(
            device_id,
            {
                "action": "index",
                "project_id": str(project_id),
                "root_path": root_path,
            },
        )

    async def queue_cancel_index_command(
        self,
        *,
        device_id: UUID,
        project_id: UUID,
    ) -> None:
        await self._pairing.set_device_command(
            device_id,
            {
                "action": "cancel_index",
                "project_id": str(project_id),
            },
        )

    async def pop_pending_command(self, device_id: UUID) -> dict | None:
        return await self._pairing.pop_device_command(device_id)

    def is_online(self, device: AgentDevice) -> bool:
        if device.last_seen_at is None:
            return False
        threshold = datetime.now(UTC) - timedelta(seconds=ONLINE_THRESHOLD_SEC)
        last_seen = device.last_seen_at
        if last_seen.tzinfo is None:
            last_seen = last_seen.replace(tzinfo=UTC)
        return last_seen >= threshold
