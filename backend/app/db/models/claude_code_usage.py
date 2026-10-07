import uuid
from datetime import datetime

from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, Integer, String, text
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.mixins import UUIDPrimaryKeyMixin


class ClaudeCodeUsageEvent(UUIDPrimaryKeyMixin, Base):
    """One row per Claude Code CLI turn (Stop hook) — tokens and model only,
    no cost: Claude Code hooks never expose pricing, only token counts read
    from the turn's transcript file. See agent/internal/claudecode/assets/
    prism_context_hook.py's handle_stop for the reporting side.
    """

    __tablename__ = "claude_code_usage_events"
    __table_args__ = (
        Index("ix_claude_code_usage_events_user_created", "user_id", "created_at"),
        Index("ix_claude_code_usage_events_device_created", "device_id", "created_at"),
    )

    user_id: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    device_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("extension_devices.id", ondelete="SET NULL"),
        nullable=True,
    )

    project_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    claude_session_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    model: Mapped[str] = mapped_column(String(128), nullable=False, server_default=text("''"))

    input_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    cache_creation_tokens: Mapped[int] = mapped_column(
        BigInteger, nullable=False, server_default=text("0")
    )
    cache_read_tokens: Mapped[int] = mapped_column(
        BigInteger, nullable=False, server_default=text("0")
    )
    output_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    total_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    message_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
