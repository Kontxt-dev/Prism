import uuid
from typing import TYPE_CHECKING

from sqlalchemy import ForeignKey, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.db.mixins import TimestampMixin

if TYPE_CHECKING:
    from app.db.models.project import Project


class ProjectPreference(TimestampMixin, Base):
    __tablename__ = "project_preferences"

    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="CASCADE"),
        primary_key=True,
    )
    output_style: Mapped[str | None] = mapped_column(String(32))
    default_mode: Mapped[str | None] = mapped_column(String(32))
    default_approval_mode: Mapped[str | None] = mapped_column(String(16))
    change_budget_json: Mapped[dict | None] = mapped_column(JSONB)
    constraints: Mapped[str | None] = mapped_column(Text)

    project: Mapped["Project"] = relationship(back_populates="preferences")
