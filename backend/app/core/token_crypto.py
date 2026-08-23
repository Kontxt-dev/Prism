from __future__ import annotations

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken

from app.config import settings
from app.core.exceptions import ValidationError


def _data_encryption_secret() -> str:
    """Prefer a separately rotatable data key; fall back to JWT only for migration."""
    dedicated = (getattr(settings, "data_encryption_key", None) or "").strip()
    if dedicated:
        return dedicated
    return settings.jwt_secret


def _fernet() -> Fernet:
    key = base64.urlsafe_b64encode(
        hashlib.sha256(_data_encryption_secret().encode()).digest()
    )
    return Fernet(key)


def encrypt_secret(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode()


def decrypt_secret(value: str) -> str:
    try:
        return _fernet().decrypt(value.encode()).decode()
    except InvalidToken as exc:
        raise ValidationError("Stored credential is invalid") from exc
