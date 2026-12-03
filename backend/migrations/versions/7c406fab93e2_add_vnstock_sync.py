"""Allow structured Vnstock sync tasks."""
from alembic import op

revision = "7c406fab93e2"
down_revision = "f0a13d670e82"
branch_labels = None
depends_on = None

TABLE = "background_tasks"
TYPE = "ck_background_tasks_type"
PAYLOAD = "ck_background_tasks_payload"
OLD_TYPES = "task_type IN ('HNX_SYNC', 'REPORT_EXTRACTION')"
OLD_PAYLOAD = (
    "(task_type = 'REPORT_EXTRACTION' AND extraction_job_id IS NOT NULL) OR "
    "(task_type = 'HNX_SYNC' AND company_profile_id IS NOT NULL "
    "AND data_source_id IS NOT NULL AND fiscal_year IS NOT NULL AND market_code IS NOT NULL)"
)


def upgrade():
    op.drop_constraint(PAYLOAD, TABLE, type_="check")
    op.drop_constraint(TYPE, TABLE, type_="check")
    op.create_check_constraint(TYPE, TABLE, "task_type IN ('HNX_SYNC', 'VNSTOCK_SYNC', 'REPORT_EXTRACTION')")
    op.create_check_constraint(
        PAYLOAD, TABLE,
        OLD_PAYLOAD + " OR (task_type = 'VNSTOCK_SYNC' AND company_profile_id IS NOT NULL "
        "AND data_source_id IS NOT NULL AND fiscal_year IS NOT NULL AND market_code IS NULL)",
    )


def downgrade():
    op.execute("DELETE FROM background_tasks WHERE task_type = 'VNSTOCK_SYNC'")
    op.drop_constraint(PAYLOAD, TABLE, type_="check")
    op.drop_constraint(TYPE, TABLE, type_="check")
    op.create_check_constraint(TYPE, TABLE, OLD_TYPES)
    op.create_check_constraint(PAYLOAD, TABLE, OLD_PAYLOAD)
