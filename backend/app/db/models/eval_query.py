"""Database model for storing evaluation queries."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import Column, DateTime, String, Text, JSON
from sqlalchemy.dialects.postgresql import UUID as PGUUID

from app.db.base_class import Base


class EvalQuery(Base):
    """Evaluation query with gold standard answers for measuring retrieval quality."""

    __tablename__ = "eval_queries"

    id = Column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    project_id = Column(PGUUID(as_uuid=True), nullable=False, index=True)
    query_text = Column(Text, nullable=False)
    gold_work_key = Column(String(255), nullable=True)  # KAN-115 or notion:abc123
    gold_files_json = Column(JSON, nullable=False, default=list)  # list[str]
    gold_symbols_json = Column(JSON, nullable=True)  # list[str] | None
    created_at = Column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC))
