import uuid
from typing import Any

from sqlalchemy import ForeignKey, String, Text, JSON, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.mixins import TimestampMixin, UUIDPrimaryKeyMixin


class ChatConversation(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A first-party multi-turn chat thread, scoped to a project."""

    __tablename__ = "chat_conversations"

    user_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    mode: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=text("'chat'"), index=True
    )
    title: Mapped[str | None] = mapped_column(String(200), nullable=True)
    canvas_content: Mapped[str | None] = mapped_column(Text, nullable=True)
    pinned_work_keys: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    planning_state: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
