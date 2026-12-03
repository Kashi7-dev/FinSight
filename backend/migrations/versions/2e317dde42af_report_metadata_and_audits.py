"""Add company and report metadata and statement item audit trail."""

from alembic import op
import sqlalchemy as sa

revision = "2e317dde42af"
down_revision = "525016680498"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("company_profiles", sa.Column("country_code", sa.String(2)))
    op.add_column("company_profiles", sa.Column("industry", sa.String(100)))
    op.add_column("financial_reports", sa.Column("presentation_unit", sa.String(30)))
    op.add_column("financial_reports", sa.Column("audit_status", sa.String(20)))
    op.add_column("forecast_runs", sa.Column("training_snapshot", sa.JSON()))
    op.add_column("document_chunks", sa.Column("source_url", sa.String(1000)))
    op.add_column("metric_runs", sa.Column("report_id", sa.Uuid()))
    op.create_foreign_key("fk_metric_runs_report", "metric_runs", "financial_reports", ["report_id"], ["id"])
    op.create_table(
        "statement_item_audits",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("statement_item_id", sa.Uuid(), sa.ForeignKey("statement_items.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("action", sa.String(20), nullable=False),
        sa.Column("before", sa.JSON(), nullable=False),
        sa.Column("after", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_statement_item_audits_statement_item_id", "statement_item_audits", ["statement_item_id"])


def downgrade() -> None:
    op.drop_table("statement_item_audits")
    op.drop_constraint("fk_metric_runs_report", "metric_runs", type_="foreignkey")
    op.drop_column("metric_runs", "report_id")
    op.drop_column("document_chunks", "source_url")
    op.drop_column("forecast_runs", "training_snapshot")
    op.drop_column("financial_reports", "audit_status")
    op.drop_column("financial_reports", "presentation_unit")
    op.drop_column("company_profiles", "industry")
    op.drop_column("company_profiles", "country_code")
