"""Keep the report scope of saved chat sessions."""

import sqlalchemy as sa
from alembic import op

revision = "f0a13d670e82"
down_revision = "a14c29f5d071"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("chat_sessions", sa.Column("report_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "fk_chat_sessions_report_id", "chat_sessions", "financial_reports", ["report_id"], ["id"]
    )


def downgrade() -> None:
    op.drop_constraint("fk_chat_sessions_report_id", "chat_sessions", type_="foreignkey")
    op.drop_column("chat_sessions", "report_id")
