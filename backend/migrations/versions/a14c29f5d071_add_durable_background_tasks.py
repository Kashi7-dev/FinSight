"""Add durable background task queue."""

from alembic import op
import sqlalchemy as sa

revision = "a14c29f5d071"
down_revision = "2e317dde42af"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "background_tasks",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("task_type", sa.String(length=30), nullable=False),
        sa.Column("status", sa.String(length=20), server_default="QUEUED", nullable=False),
        sa.Column("extraction_job_id", sa.Uuid(), nullable=True),
        sa.Column("company_profile_id", sa.Uuid(), nullable=True),
        sa.Column("data_source_id", sa.Uuid(), nullable=True),
        sa.Column("fiscal_year", sa.Integer(), nullable=True),
        sa.Column("market_code", sa.String(length=2), nullable=True),
        sa.Column("attempt_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("max_attempts", sa.Integer(), server_default="3", nullable=False),
        sa.Column("available_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.CheckConstraint("task_type IN ('HNX_SYNC', 'REPORT_EXTRACTION')", name="ck_background_tasks_type"),
        sa.CheckConstraint("status IN ('QUEUED', 'PROCESSING', 'COMPLETED', 'FAILED')", name="ck_background_tasks_status"),
        sa.CheckConstraint("attempt_count >= 0 AND max_attempts >= 1 AND attempt_count <= max_attempts", name="ck_background_tasks_attempts"),
        sa.CheckConstraint(
            "(task_type = 'REPORT_EXTRACTION' AND extraction_job_id IS NOT NULL) OR "
            "(task_type = 'HNX_SYNC' AND company_profile_id IS NOT NULL "
            "AND data_source_id IS NOT NULL AND fiscal_year IS NOT NULL AND market_code IS NOT NULL)",
            name="ck_background_tasks_payload",
        ),
        sa.ForeignKeyConstraint(["extraction_job_id"], ["extraction_jobs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["company_profile_id"], ["company_profiles.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["data_source_id"], ["data_sources.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_background_tasks_claim", "background_tasks", ["status", "available_at", "created_at"])
    op.create_index("uq_background_tasks_extraction_job", "background_tasks", ["extraction_job_id"], unique=True)


def downgrade() -> None:
    op.drop_index("uq_background_tasks_extraction_job", table_name="background_tasks")
    op.drop_index("ix_background_tasks_claim", table_name="background_tasks")
    op.drop_table("background_tasks")
