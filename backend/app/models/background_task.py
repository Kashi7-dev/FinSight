from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class BackgroundTask(Base):
    """Durable queue entry for work that must survive API restarts."""

    __tablename__ = "background_tasks"
    __table_args__ = (
        CheckConstraint(
            "task_type IN ('HNX_SYNC', 'VNSTOCK_SYNC', 'REPORT_EXTRACTION')",
            name="ck_background_tasks_type",
        ),
        CheckConstraint(
            "status IN ('QUEUED', 'PROCESSING', 'COMPLETED', 'FAILED')",
            name="ck_background_tasks_status",
        ),
        CheckConstraint(
            "attempt_count >= 0 AND max_attempts >= 1 AND attempt_count <= max_attempts",
            name="ck_background_tasks_attempts",
        ),
        CheckConstraint(
            "(task_type = 'REPORT_EXTRACTION' AND extraction_job_id IS NOT NULL) OR "
            "(task_type = 'HNX_SYNC' AND company_profile_id IS NOT NULL "
            "AND data_source_id IS NOT NULL AND fiscal_year IS NOT NULL "
            "AND market_code IS NOT NULL) OR "
            "(task_type = 'VNSTOCK_SYNC' AND (company_profile_id IS NOT NULL OR ticker_symbol IS NOT NULL) "
            "AND data_source_id IS NOT NULL AND fiscal_year IS NOT NULL "
            "AND market_code IS NULL)",
            name="ck_background_tasks_payload",
        ),
        Index("ix_background_tasks_claim", "status", "available_at", "created_at"),
        Index("uq_background_tasks_extraction_job", "extraction_job_id", unique=True),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    task_type: Mapped[str] = mapped_column(String(30), nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="QUEUED", server_default="QUEUED"
    )
    extraction_job_id: Mapped[UUID | None] = mapped_column(
        Uuid, ForeignKey("extraction_jobs.id", ondelete="CASCADE"), nullable=True
    )
    company_profile_id: Mapped[UUID | None] = mapped_column(
        Uuid, ForeignKey("company_profiles.id", ondelete="CASCADE"), nullable=True
    )
    data_source_id: Mapped[UUID | None] = mapped_column(
        Uuid, ForeignKey("data_sources.id"), nullable=True
    )
    fiscal_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ticker_symbol: Mapped[str | None] = mapped_column(String(6), nullable=True)
    market_code: Mapped[str | None] = mapped_column(String(2), nullable=True)
    attempt_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    max_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=3, server_default=text("3")
    )
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
