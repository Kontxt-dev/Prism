import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.mixins import TimestampMixin, UUIDPrimaryKeyMixin


class ProjectBinding(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "project_bindings"

    project_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    provider: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    external_workspace_id: Mapped[str] = mapped_column(String(128), nullable=False)
    external_resource_id: Mapped[str] = mapped_column(String(128), nullable=False)
    external_meta_json: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    sync_cursor: Mapped[str | None] = mapped_column(Text, nullable=True)
    sync_status: Mapped[str] = mapped_column(
        String(32), nullable=False, server_default=text("'pending'")
    )
    # Live progress for an in-flight sync job — "fetching" while pulling pages
    # from the provider API, "processing" while persisting/embedding them.
    # Cleared back to null once the job finishes or fails.
    sync_stage: Mapped[str | None] = mapped_column(String(32), nullable=True)
    sync_progress_completed: Mapped[int | None] = mapped_column(nullable=True)
    sync_progress_total: Mapped[int | None] = mapped_column(nullable=True)
    entity_count: Mapped[int] = mapped_column(nullable=False, server_default=text("0"))
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(nullable=False, server_default=text("true"))
