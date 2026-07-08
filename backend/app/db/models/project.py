import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.enums import IndexStatus, ProjectSource
from app.db.base import Base
from app.db.mixins import CreatedAtMixin, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.db.models.project_preference import ProjectPreference
    from app.db.models.task import Task
    from app.db.models.user import User


class Project(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "projects"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    # root_path = container-side path (what scanner reads)
    root_path: Mapped[str] = mapped_column(Text, nullable=False)
    # host_root_path = the path Bridge sends (user's Mac path)
    host_root_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    source: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        server_default=ProjectSource.MANUAL,
    )
    stack_json: Mapped[dict | None] = mapped_column(JSONB)
    profile_json: Mapped[dict | None] = mapped_column(JSONB)
    index_status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        server_default=IndexStatus.PENDING,
        index=True,
    )
    index_error: Mapped[str | None] = mapped_column(Text)
    file_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deep_scan_progress: Mapped[float | None] = mapped_column(nullable=True)

    user: Mapped["User"] = relationship(back_populates="projects")
    files: Mapped[list["ProjectFile"]] = relationship(
        back_populates="project",
        cascade="all, delete-orphan",
    )
    edges: Mapped[list["ProjectEdge"]] = relationship(
        back_populates="project",
        cascade="all, delete-orphan",
    )
    events: Mapped[list["ProjectEvent"]] = relationship(
        back_populates="project",
        cascade="all, delete-orphan",
    )
    tasks: Mapped[list["Task"]] = relationship(back_populates="project")
    preferences: Mapped["ProjectPreference | None"] = relationship(
        back_populates="project",
        uselist=False,
        cascade="all, delete-orphan",
    )

    __table_args__ = (
        UniqueConstraint("user_id", "root_path", name="uq_projects_user_id_root_path"),
        Index("ix_projects_user_id_index_status", "user_id", "index_status"),
    )


class ProjectFile(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "project_files"

    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    path: Mapped[str] = mapped_column(Text, nullable=False)
    language: Mapped[str | None] = mapped_column(String(32))
    domain: Mapped[str | None] = mapped_column(String(32))
    summary: Mapped[str | None] = mapped_column(Text)
    symbols_json: Mapped[dict | None] = mapped_column(JSONB)
    imports_json: Mapped[dict | None] = mapped_column(JSONB)
    content_hash: Mapped[str | None] = mapped_column(String(64))
    embedding_point_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    symbol_count: Mapped[int | None] = mapped_column(Integer)
    last_indexed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deep_indexed: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))

    project: Mapped["Project"] = relationship(back_populates="files")

    __table_args__ = (
        UniqueConstraint("project_id", "path", name="uq_project_files_project_id_path"),
        Index("ix_project_files_project_id_domain", "project_id", "domain"),
    )


class ProjectEvent(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "project_events"

    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
    )
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    payload_json: Mapped[dict | None] = mapped_column(JSONB)

    project: Mapped["Project"] = relationship(back_populates="events")

    __table_args__ = (
        Index("ix_project_events_project_id_created_at", "project_id", "created_at"),
    )


class ProjectEdge(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "project_edges"

    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    from_path: Mapped[str] = mapped_column(Text, nullable=False)
    to_path: Mapped[str] = mapped_column(Text, nullable=False)
    edge_type: Mapped[str] = mapped_column(String(32), nullable=False, server_default="import")
    symbol: Mapped[str | None] = mapped_column(String(255))
    line: Mapped[int | None] = mapped_column(Integer)

    project: Mapped["Project"] = relationship(back_populates="edges")

    __table_args__ = (
        UniqueConstraint(
            "project_id",
            "from_path",
            "to_path",
            "edge_type",
            "symbol",
            name="uq_project_edges_unique",
        ),
        Index("ix_project_edges_project_id_to_path", "project_id", "to_path"),
    )
