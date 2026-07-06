import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.enums import ExpertiseLevel, OutputStyle, ScopeMode, ApprovalMode
from app.db.base import Base
from app.db.mixins import TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.db.models.project import Project
    from app.db.models.task import Task
    from app.db.models.user_connection import UserConnection


class User(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "users"

    email: Mapped[str] = mapped_column(String(320), unique=True, nullable=False, index=True)
    password_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    full_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    company: Mapped[str | None] = mapped_column(String(120), nullable=True)
    job_title: Mapped[str | None] = mapped_column(String(120), nullable=True)
    terms_accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    terms_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    api_key_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    api_key_prefix: Mapped[str | None] = mapped_column(String(12), nullable=True, index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))

    preferences: Mapped["UserPreference | None"] = relationship(
        back_populates="user",
        uselist=False,
        cascade="all, delete-orphan",
    )
    projects: Mapped[list["Project"]] = relationship(back_populates="user")
    tasks: Mapped[list["Task"]] = relationship(back_populates="user")
    connections: Mapped[list["UserConnection"]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
    )


class UserPreference(TimestampMixin, Base):
    __tablename__ = "user_preferences"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    output_style: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        server_default=OutputStyle.BALANCED,
    )
    expertise_level: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        server_default=ExpertiseLevel.INTERMEDIATE,
    )
    preferred_model: Mapped[str | None] = mapped_column(String(64))
    domain_tags: Mapped[list[str]] = mapped_column(
        ARRAY(Text),
        nullable=False,
        server_default=text("'{}'"),
    )
    constraints: Mapped[str | None] = mapped_column(Text)
    default_mode: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        server_default=ScopeMode.COMPANION,
    )
    default_approval_mode: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        server_default=ApprovalMode.STEP,
    )
    change_budget_json: Mapped[dict | None] = mapped_column(JSONB)
    learned_domain_tags: Mapped[list[str]] = mapped_column(
        ARRAY(Text),
        nullable=False,
        server_default=text("'{}'"),
    )
    learned_constraints: Mapped[str | None] = mapped_column(Text)
    auto_learn_preferences: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("false"),
    )
    change_budget_version: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("1"),
    )
    onboarding_completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    onboarding_skipped: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("false"),
    )
    active_preset: Mapped[str | None] = mapped_column(String(32))
    last_learning_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    user: Mapped["User"] = relationship(back_populates="preferences")

    __table_args__ = (
        Index("ix_user_preferences_domain_tags", "domain_tags", postgresql_using="gin"),
    )
