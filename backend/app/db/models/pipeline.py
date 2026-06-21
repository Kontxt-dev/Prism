import uuid
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.enums import ApprovalMode, NodeStatus, RunStatus
from app.db.base import Base
from app.db.mixins import CreatedAtMixin, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.db.models.task import Task
    from app.db.models.user import User


class PromptRun(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "prompt_runs"

    task_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tasks.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    graph_json: Mapped[dict | None] = mapped_column(JSONB)
    scope_policy_json: Mapped[dict | None] = mapped_column(JSONB)
    user_preferences_json: Mapped[dict | None] = mapped_column(JSONB)
    approval_mode: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        server_default=ApprovalMode.STEP,
    )
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        server_default=RunStatus.PENDING,
        index=True,
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_message: Mapped[str | None] = mapped_column(Text)

    task: Mapped["Task"] = relationship(back_populates="runs")
    user: Mapped["User"] = relationship()
    nodes: Mapped[list["PromptNode"]] = relationship(
        back_populates="run",
        cascade="all, delete-orphan",
        order_by="PromptNode.exec_order",
    )
    feedback_entries: Mapped[list["Feedback"]] = relationship(
        back_populates="run",
        cascade="all, delete-orphan",
    )

    __table_args__ = (
        Index("ix_prompt_runs_user_id_created_at", "user_id", "created_at"),
    )


class PromptNode(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "prompt_nodes"

    run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("prompt_runs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    node_key: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str | None] = mapped_column(String(255))
    node_type: Mapped[str | None] = mapped_column(String(32))
    original_prompt: Mapped[str | None] = mapped_column(Text)
    optimized_prompt: Mapped[str | None] = mapped_column(Text)
    target_files: Mapped[list[str]] = mapped_column(
        ARRAY(Text),
        nullable=False,
        server_default=text("'{}'"),
    )
    model: Mapped[str | None] = mapped_column(String(64))
    result_text: Mapped[str | None] = mapped_column(Text)
    quality_score: Mapped[Decimal | None] = mapped_column(Numeric(4, 3))
    tokens_used: Mapped[int | None] = mapped_column(Integer)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        server_default=NodeStatus.PENDING,
        index=True,
    )
    exec_order: Mapped[int | None] = mapped_column(Integer)
    error_message: Mapped[str | None] = mapped_column(Text)

    run: Mapped["PromptRun"] = relationship(back_populates="nodes")
    feedback_entries: Mapped[list["Feedback"]] = relationship(back_populates="node")

    __table_args__ = (
        UniqueConstraint("run_id", "node_key", name="uq_prompt_nodes_run_id_node_key"),
        CheckConstraint(
            "quality_score IS NULL OR (quality_score >= 0 AND quality_score <= 1)",
            name="ck_prompt_nodes_quality_score_range",
        ),
    )


class Feedback(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "feedback"

    run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("prompt_runs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    node_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("prompt_nodes.id", ondelete="SET NULL"),
        nullable=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_rating: Mapped[int | None] = mapped_column(SmallInteger)
    user_edit: Mapped[str | None] = mapped_column(Text)
    was_accepted: Mapped[bool | None] = mapped_column()

    run: Mapped["PromptRun"] = relationship(back_populates="feedback_entries")
    node: Mapped["PromptNode | None"] = relationship(back_populates="feedback_entries")

    __table_args__ = (
        CheckConstraint(
            "user_rating IS NULL OR (user_rating >= 1 AND user_rating <= 5)",
            name="ck_feedback_user_rating_range",
        ),
    )
