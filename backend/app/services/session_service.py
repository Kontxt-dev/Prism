import json
import secrets
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from uuid import UUID, uuid4

from app.config import settings
from app.core.exceptions import UnauthorizedError
from app.core.logging import get_logger
from app.core.security import create_access_token
from app.infrastructure.redis_client import get_redis

logger = get_logger(__name__)

SESSION_PREFIX = "auth:session:"
REFRESH_PREFIX = "auth:refresh:"


@dataclass(frozen=True)
class AuthTokens:
    access_token: str
    refresh_token: str
    expires_in: int
    refresh_expires_at: datetime
    session_id: str


@dataclass(frozen=True)
class SessionRecord:
    session_id: str
    user_id: UUID
    created_at: datetime
    refresh_expires_at: datetime


class SessionStore:
    async def create(self, user_id: UUID) -> tuple[SessionRecord, str]:
        raise NotImplementedError

    async def get(self, session_id: str) -> SessionRecord | None:
        raise NotImplementedError

    async def resolve_refresh(self, refresh_token: str) -> SessionRecord | None:
        raise NotImplementedError

    async def rotate(self, refresh_token: str) -> tuple[SessionRecord, str] | None:
        raise NotImplementedError

    async def revoke(self, session_id: str) -> None:
        raise NotImplementedError

    async def revoke_by_refresh(self, refresh_token: str) -> None:
        raise NotImplementedError


def _hash_refresh_token(refresh_token: str) -> str:
    return sha256(refresh_token.encode("utf-8")).hexdigest()


def _generate_refresh_token() -> str:
    return secrets.token_urlsafe(48)


def _refresh_ttl_seconds() -> int:
    return settings.session_refresh_expire_days * 24 * 60 * 60


def _serialize_session(record: SessionRecord, refresh_hash: str) -> str:
    return json.dumps(
        {
            "user_id": str(record.user_id),
            "created_at": record.created_at.isoformat(),
            "refresh_expires_at": record.refresh_expires_at.isoformat(),
            "refresh_hash": refresh_hash,
        }
    )


def _deserialize_session(session_id: str, payload: str) -> SessionRecord:
    data = json.loads(payload)
    return SessionRecord(
        session_id=session_id,
        user_id=UUID(data["user_id"]),
        created_at=datetime.fromisoformat(data["created_at"]),
        refresh_expires_at=datetime.fromisoformat(data["refresh_expires_at"]),
    )


def _build_tokens(
    record: SessionRecord,
    refresh_token: str,
    email: str,
    *,
    must_change_password: bool = False,
) -> AuthTokens:
    access_token = create_access_token(
        user_id=record.user_id,
        email=email,
        session_id=record.session_id,
        must_change_password=must_change_password,
    )
    expires_in = settings.jwt_access_expire_minutes * 60
    return AuthTokens(
        access_token=access_token,
        refresh_token=refresh_token,
        expires_in=expires_in,
        refresh_expires_at=record.refresh_expires_at,
        session_id=record.session_id,
    )


class MemorySessionStore(SessionStore):
    def __init__(self) -> None:
        self._sessions: dict[str, tuple[SessionRecord, str]] = {}
        self._refresh_index: dict[str, str] = {}

    async def create(self, user_id: UUID) -> tuple[SessionRecord, str]:
        session_id = str(uuid4())
        refresh_token = _generate_refresh_token()
        now = datetime.now(UTC)
        record = SessionRecord(
            session_id=session_id,
            user_id=user_id,
            created_at=now,
            refresh_expires_at=now + timedelta(days=settings.session_refresh_expire_days),
        )
        self._sessions[session_id] = (record, _hash_refresh_token(refresh_token))
        self._refresh_index[_hash_refresh_token(refresh_token)] = session_id
        return record, refresh_token

    async def get(self, session_id: str) -> SessionRecord | None:
        stored = self._sessions.get(session_id)
        if stored is None:
            return None
        record, _ = stored
        if record.refresh_expires_at <= datetime.now(UTC):
            await self.revoke(session_id)
            return None
        return record

    async def resolve_refresh(self, refresh_token: str) -> SessionRecord | None:
        session_id = self._refresh_index.get(_hash_refresh_token(refresh_token))
        if session_id is None:
            return None
        return await self.get(session_id)

    async def rotate(self, refresh_token: str) -> tuple[SessionRecord, str] | None:
        record = await self.resolve_refresh(refresh_token)
        if record is None:
            return None
        await self.revoke(record.session_id)
        return await self.create(record.user_id)

    async def revoke(self, session_id: str) -> None:
        stored = self._sessions.pop(session_id, None)
        if stored is None:
            return
        _, refresh_hash = stored
        self._refresh_index.pop(refresh_hash, None)

    async def revoke_by_refresh(self, refresh_token: str) -> None:
        session_id = self._refresh_index.get(_hash_refresh_token(refresh_token))
        if session_id is not None:
            await self.revoke(session_id)


class RedisSessionStore(SessionStore):
    async def create(self, user_id: UUID) -> tuple[SessionRecord, str]:
        redis = get_redis()
        session_id = str(uuid4())
        refresh_token = _generate_refresh_token()
        refresh_hash = _hash_refresh_token(refresh_token)
        now = datetime.now(UTC)
        record = SessionRecord(
            session_id=session_id,
            user_id=user_id,
            created_at=now,
            refresh_expires_at=now + timedelta(days=settings.session_refresh_expire_days),
        )
        ttl = _refresh_ttl_seconds()
        pipe = redis.pipeline()
        pipe.set(f"{SESSION_PREFIX}{session_id}", _serialize_session(record, refresh_hash), ex=ttl)
        pipe.set(f"{REFRESH_PREFIX}{refresh_hash}", session_id, ex=ttl)
        await pipe.execute()
        return record, refresh_token

    async def get(self, session_id: str) -> SessionRecord | None:
        redis = get_redis()
        payload = await redis.get(f"{SESSION_PREFIX}{session_id}")
        if payload is None:
            return None
        record = _deserialize_session(session_id, payload)
        if record.refresh_expires_at <= datetime.now(UTC):
            await self.revoke(session_id)
            return None
        return record

    async def resolve_refresh(self, refresh_token: str) -> SessionRecord | None:
        redis = get_redis()
        session_id = await redis.get(f"{REFRESH_PREFIX}{_hash_refresh_token(refresh_token)}")
        if session_id is None:
            return None
        return await self.get(session_id)

    async def rotate(self, refresh_token: str) -> tuple[SessionRecord, str] | None:
        record = await self.resolve_refresh(refresh_token)
        if record is None:
            return None
        await self.revoke(record.session_id)
        return await self.create(record.user_id)

    async def revoke(self, session_id: str) -> None:
        redis = get_redis()
        payload = await redis.get(f"{SESSION_PREFIX}{session_id}")
        pipe = redis.pipeline()
        pipe.delete(f"{SESSION_PREFIX}{session_id}")
        if payload is not None:
            refresh_hash = json.loads(payload).get("refresh_hash")
            if refresh_hash:
                pipe.delete(f"{REFRESH_PREFIX}{refresh_hash}")
        await pipe.execute()

    async def revoke_by_refresh(self, refresh_token: str) -> None:
        redis = get_redis()
        refresh_hash = _hash_refresh_token(refresh_token)
        session_id = await redis.get(f"{REFRESH_PREFIX}{refresh_hash}")
        if session_id is None:
            return
        pipe = redis.pipeline()
        pipe.delete(f"{REFRESH_PREFIX}{refresh_hash}")
        pipe.delete(f"{SESSION_PREFIX}{session_id}")
        await pipe.execute()


class SessionService:
    def __init__(self, store: SessionStore) -> None:
        self._store = store

    async def create_session(
        self, *, user_id: UUID, email: str, must_change_password: bool = False
    ) -> AuthTokens:
        record, refresh_token = await self._store.create(user_id)
        tokens = _build_tokens(
            record, refresh_token, email, must_change_password=must_change_password
        )
        logger.info("session.created", session_id=record.session_id, user_id=str(user_id))
        return tokens

    async def refresh_session(
        self, refresh_token: str, *, email: str, must_change_password: bool = False
    ) -> AuthTokens:
        rotated = await self._store.rotate(refresh_token.strip())
        if rotated is None:
            raise UnauthorizedError("Session expired or invalid. Please sign in again.")

        record, new_refresh_token = rotated
        tokens = _build_tokens(
            record, new_refresh_token, email, must_change_password=must_change_password
        )
        logger.info("session.refreshed", session_id=record.session_id, user_id=str(record.user_id))
        return tokens

    async def resolve_refresh_user_id(self, refresh_token: str) -> UUID | None:
        record = await self._store.resolve_refresh(refresh_token.strip())
        return record.user_id if record else None

    async def get_session(self, session_id: str) -> SessionRecord | None:
        return await self._store.get(session_id)

    async def logout(self, *, session_id: str | None = None, refresh_token: str | None = None) -> None:
        if refresh_token:
            await self._store.revoke_by_refresh(refresh_token.strip())
            logger.info("session.revoked", method="refresh_token")
            return
        if session_id:
            await self._store.revoke(session_id)
            logger.info("session.revoked", session_id=session_id, method="session_id")
            return
        raise UnauthorizedError("No active session to revoke")

    def access_token_remaining_seconds(self, exp_timestamp: int) -> int:
        return max(0, exp_timestamp - int(time.time()))


_session_service: SessionService | None = None


def init_session_service(*, testing: bool) -> SessionService:
    global _session_service
    store: SessionStore = MemorySessionStore() if testing else RedisSessionStore()
    _session_service = SessionService(store)
    return _session_service


def get_session_service() -> SessionService:
    if _session_service is None:
        msg = "Session service is not initialized"
        raise RuntimeError(msg)
    return _session_service
