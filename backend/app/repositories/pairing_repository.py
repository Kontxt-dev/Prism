import secrets
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.pairing import PairingCode

PAIRING_CODE_TTL_MINUTES = 15
_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # unambiguous chars


class PairingRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    @staticmethod
    def _generate_code() -> str:
        part = lambda n: "".join(secrets.choice(_ALPHABET) for _ in range(n))  # noqa: E731
        return f"{part(4)}-{part(4)}"

    async def create(self, *, user_id: UUID, connector_slug: str = "cursor") -> PairingCode:
        code_str = self._generate_code()
        expires_at = datetime.now(UTC) + timedelta(minutes=PAIRING_CODE_TTL_MINUTES)
        code = PairingCode(
            user_id=user_id,
            connector_slug=connector_slug,
            code=code_str,
            expires_at=expires_at,
        )
        self._session.add(code)
        await self._session.flush()
        return code

    async def get_by_code(self, code: str) -> PairingCode | None:
        stmt = select(PairingCode).where(PairingCode.code == code.upper().strip())
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def mark_used(self, code: PairingCode, device_token: str) -> None:
        code.used = True
        code.device_token = device_token
        await self._session.flush()
