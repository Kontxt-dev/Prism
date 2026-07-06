import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, String
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.mixins import CreatedAtMixin


class PairingCode(CreatedAtMixin, Base):
    """Short-lived 8-char device-flow pairing code (e.g. ABCD-1234).

    Flow:
      1. UI calls POST /connections/cursor/pair  → creates this row
      2. UI shows the 8-char code to the user
      3. Bridge calls POST /connections/cursor/exchange?code=ABCD-1234 → gets device token
      4. Backend marks code used; Bridge proceeds to register heartbeat
    """

    __tablename__ = "pairing_codes"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    connector_slug: Mapped[str] = mapped_column(String(64), nullable=False, default="cursor")
    code: Mapped[str] = mapped_column(String(16), nullable=False, unique=True, index=True)
    device_token: Mapped[str | None] = mapped_column(String(128), nullable=True)
    used: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
