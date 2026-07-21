import uuid
from datetime import datetime

from sqlalchemy import DateTime, Float, ForeignKey, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.mixins import CreatedAtMixin, UUIDPrimaryKeyMixin


class ContextRelation(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "context_relations"

    project_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    from_entity_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("work_entities.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    to_target_type: Mapped[str] = mapped_column(String(32), nullable=False)
    to_target_id: Mapped[str] = mapped_column(String(255), nullable=False)
    relation_type: Mapped[str] = mapped_column(String(32), nullable=False)
    confidence: Mapped[float] = mapped_column(Float, nullable=False, server_default=text("0.5"))
    source: Mapped[str] = mapped_column(String(32), nullable=False, server_default=text("'inferred'"))
    evidence_json: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    last_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    user_confirmed: Mapped[bool] = mapped_column(nullable=False, server_default=text("false"))
    user_rejected: Mapped[bool] = mapped_column(nullable=False, server_default=text("false"))
