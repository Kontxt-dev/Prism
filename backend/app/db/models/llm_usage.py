import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.mixins import UUIDPrimaryKeyMixin


class LlmUsageEvent(UUIDPrimaryKeyMixin, Base):
    """One row per Vertex API call — append-only, retained ~90 days.

    Attribution columns are nullable and carry no foreign keys: a usage row is
    a billing record and must survive the deletion of the user, project, or
    conversation it describes.
    """

    __tablename__ = "llm_usage_events"
    __table_args__ = (
        Index("ix_llm_usage_events_user_created", "user_id", "created_at"),
        Index("ix_llm_usage_events_org_created", "org_id", "created_at"),
        Index("ix_llm_usage_events_project_created", "project_id", "created_at"),
        Index("ix_llm_usage_events_operation_created", "operation", "created_at"),
        Index(
            "uq_llm_usage_events_vendor_response",
            "vendor_response_id",
            unique=True,
            postgresql_where=text("vendor_response_id IS NOT NULL"),
        ),
    )

    user_id: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    org_id: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    project_id: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)

    operation: Mapped[str] = mapped_column(String(64), nullable=False, server_default=text("'unknown'"))
    pool: Mapped[str] = mapped_column(String(32), nullable=False, server_default=text("'default'"))
    provider: Mapped[str] = mapped_column(String(32), nullable=False, server_default=text("'vertex'"))
    model: Mapped[str] = mapped_column(String(128), nullable=False, server_default=text("''"))
    # The model Vertex actually served; cost is computed from this, not `model`.
    model_version: Mapped[str | None] = mapped_column(String(128), nullable=True)
    traffic_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    call_kind: Mapped[str] = mapped_column(String(16), nullable=False, server_default=text("'generate'"))
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))

    prompt_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    cached_prompt_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    output_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    thoughts_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    tool_prompt_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    total_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    modality_json: Mapped[dict | None] = mapped_column(JSONB, nullable=True)

    finish_reason: Mapped[str | None] = mapped_column(String(32), nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default=text("'ok'"))
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ttft_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    usage_source: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=text("'reported'")
    )

    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(14, 6), nullable=True)
    pricing_version: Mapped[str | None] = mapped_column(String(32), nullable=True)

    vendor_response_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    correlation_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    billing_actor: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=text("'user'")
    )
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )


class LlmUsageDaily(UUIDPrimaryKeyMixin, Base):
    """Pre-aggregated rollup the dashboard reads; events are drill-down only."""

    __tablename__ = "llm_usage_daily"
    __table_args__ = (
        UniqueConstraint(
            "day",
            "user_id",
            "org_id",
            "project_id",
            "operation",
            "model_version",
            "traffic_type",
            name="uq_llm_usage_daily_bucket",
        ),
        Index("ix_llm_usage_daily_user_day", "user_id", "day"),
        Index("ix_llm_usage_daily_org_day", "org_id", "day"),
    )

    day: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    # Sentinel UUIDs stand in for NULL so the unique constraint actually fires
    # (Postgres treats every NULL as distinct in a unique index).
    user_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    org_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    operation: Mapped[str] = mapped_column(String(64), nullable=False)
    model_version: Mapped[str] = mapped_column(String(128), nullable=False)
    traffic_type: Mapped[str] = mapped_column(String(32), nullable=False)

    requests: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    errors: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    prompt_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    cached_prompt_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    output_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    thoughts_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    tool_prompt_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    total_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    cost_usd: Mapped[Decimal] = mapped_column(
        Numeric(16, 6), nullable=False, server_default=text("0")
    )
    latency_ms_sum: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


# Stand-ins for NULL in the rollup's unique key.
NIL_UUID = uuid.UUID("00000000-0000-0000-0000-000000000000")
