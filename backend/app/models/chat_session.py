from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import DateTime, ForeignKey, String, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class ChatSession(Base):
    __tablename__ = "chat_sessions"

    id: Mapped[UUID] = mapped_column(
        Uuid, primary_key=True, default=uuid4
    )
    user_id: Mapped[UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id"), nullable=True
    )
    company_profile_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("company_profiles.id"), nullable=False
    )
    report_id: Mapped[UUID | None] = mapped_column(
        Uuid, ForeignKey("financial_reports.id", name="fk_chat_sessions_report_id"), nullable=True
    )
    title: Mapped[str | None] = mapped_column(
        String(255), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )