"""Queue Vnstock imports by ticker before the company exists."""
import sqlalchemy as sa
from alembic import op

revision = "915bc74a208e"
down_revision = "7c406fab93e2"
branch_labels = None
depends_on = None

TABLE = "background_tasks"
CONSTRAINT = "ck_background_tasks_payload"
PREFIX = (
    "(task_type = 'REPORT_EXTRACTION' AND extraction_job_id IS NOT NULL) OR "
    "(task_type = 'HNX_SYNC' AND company_profile_id IS NOT NULL "
    "AND data_source_id IS NOT NULL AND fiscal_year IS NOT NULL AND market_code IS NOT NULL) OR "
    "(task_type = 'VNSTOCK_SYNC' AND "
)
SUFFIX = " AND data_source_id IS NOT NULL AND fiscal_year IS NOT NULL AND market_code IS NULL)"


def upgrade():
    op.add_column(TABLE, sa.Column("ticker_symbol", sa.String(6), nullable=True))
    op.drop_constraint(CONSTRAINT, TABLE, type_="check")
    op.create_check_constraint(CONSTRAINT, TABLE,
        PREFIX + "(company_profile_id IS NOT NULL OR ticker_symbol IS NOT NULL)" + SUFFIX)


def downgrade():
    op.execute("DELETE FROM background_tasks WHERE task_type = 'VNSTOCK_SYNC' AND company_profile_id IS NULL")
    op.drop_constraint(CONSTRAINT, TABLE, type_="check")
    op.create_check_constraint(CONSTRAINT, TABLE, PREFIX + "company_profile_id IS NOT NULL" + SUFFIX)
    op.drop_column(TABLE, "ticker_symbol")
