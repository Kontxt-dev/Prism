from __future__ import annotations

import json
import secrets
import string
from datetime import UTC, datetime
from uuid import UUID

from app.core.exceptions import NotFoundError, ValidationError
from app.core.logging import get_logger
from app.infrastructure.redis_client import get_redis

logger = get_logger(__name__)

PAIRING_TTL_SEC = 600
COMMAND_TTL_SEC = 3600


def _generate_code() -> str:
    alphabet = string.ascii_uppercase + string.digits
    part_a = "".join(secrets.choice(alphabet) for _ in range(3))
    part_b = "".join(secrets.choice(alphabet) for _ in range(3))
    return f"{part_a}-{part_b}"


class PairingService:
    async def create_pairing_code(self, user_id: UUID) -> tuple[str, datetime]:
        redis = get_redis()
        code = _generate_code()
        while await redis.exists(f"pairing:{code}"):
            code = _generate_code()
        expires_at = datetime.now(UTC).timestamp() + PAIRING_TTL_SEC
        payload = json.dumps({"user_id": str(user_id), "expires_at": expires_at})
        await redis.setex(f"pairing:{code}", PAIRING_TTL_SEC, payload)
        logger.info("pairing.code_created", user_id=str(user_id), code=code)
        return code, datetime.fromtimestamp(expires_at, tz=UTC)

    async def consume_pairing_code(self, code: str) -> UUID:
        normalized = code.strip().upper()
        redis = get_redis()
        raw = await redis.getdel(f"pairing:{normalized}")
        if raw is None:
            raise ValidationError("Pairing code is invalid or expired")
        payload = json.loads(raw)
        expires_at = float(payload["expires_at"])
        if datetime.now(UTC).timestamp() > expires_at:
            raise ValidationError("Pairing code has expired")
        return UUID(payload["user_id"])

    async def set_device_command(self, device_id: UUID, command: dict) -> None:
        redis = get_redis()
        await redis.setex(
            f"agent:command:{device_id}",
            COMMAND_TTL_SEC,
            json.dumps(command),
        )

    async def pop_device_command(self, device_id: UUID) -> dict | None:
        redis = get_redis()
        raw = await redis.getdel(f"agent:command:{device_id}")
        if raw is None:
            return None
        return json.loads(raw)

    async def clear_device_command(self, device_id: UUID) -> None:
        redis = get_redis()
        await redis.delete(f"agent:command:{device_id}")
