import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.mixins import TimestampMixin, UUIDPrimaryKeyMixin


class Project(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "projects"

    user_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    device_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("agent_devices.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    root_path: Mapped[str] = mapped_column(Text, nullable=False)
    host_root_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    source: Mapped[str] = mapped_column(String(32), nullable=False, server_default=text("'manual'"))
    index_status: Mapped[str] = mapped_column(
        String(32), nullable=False, server_default=text("'pending'")
    )
    index_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    merkle_root: Mapped[str | None] = mapped_column(String(64), nullable=True)
    index_generation: Mapped[int] = mapped_column(nullable=False, server_default=text("0"))
    file_count: Mapped[int] = mapped_column(nullable=False, server_default=text("0"))
    symbol_count: Mapped[int] = mapped_column(nullable=False, server_default=text("0"))
    enrichment_total: Mapped[int] = mapped_column(nullable=False, server_default=text("0"))
    enrichment_completed: Mapped[int] = mapped_column(nullable=False, server_default=text("0"))
    enrichment_stage: Mapped[str | None] = mapped_column(String(32), nullable=True)
    semantic_lag: Mapped[int] = mapped_column(nullable=False, server_default=text("0"))
    enrichment_heartbeat_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    enrichment_offset: Mapped[int] = mapped_column(nullable=False, server_default=text("0"))
    stack_json: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    index_cancelled_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    index_cancel_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    github_repo_full_name: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    github_default_branch: Mapped[str | None] = mapped_column(String(120), nullable=True)
    github_remote_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    index_mode: Mapped[str] = mapped_column(
        String(32), nullable=False, server_default=text("'agent_only'")
    )
    remote_head_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    local_ahead_count: Mapped[int] = mapped_column(nullable=False, server_default=text("0"))
    organization_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    is_overlay: Mapped[bool] = mapped_column(nullable=False, server_default=text("false"))
