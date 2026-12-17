"""0071 — scheduled reports (Control Center DF-19, S-48; REQ-102).

A saved report-builder template is run on a schedule: daily, weekly or monthly, at an hour
(UTC). Each run covers the period that has just ended (yesterday, last week, last month) for
a dataset with a period, and prepares a file for each recipient, under that recipient's own
rights at the time, as a background job (``export_jobs.schedule_id``). When the file is ready
(or could not be prepared), the recipient is told in the platform and by email, with a link to
Downloads and no data. The scheduled cron that prepares downloads also runs the schedules.
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID

from alembic import op

revision = "0071"
down_revision = "0070"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '15s'")
    op.create_table(
        "report_schedules",
        sa.Column(
            "id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")
        ),
        sa.Column(
            "template_id",
            UUID(as_uuid=True),
            sa.ForeignKey("report_templates.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "owner_id",
            UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("frequency", sa.Text(), nullable=False),
        sa.Column("weekday", sa.SmallInteger()),  # weekly: 0 Monday … 6 Sunday
        sa.Column("month_day", sa.SmallInteger()),  # monthly: 1 … 28
        sa.Column("hour", sa.SmallInteger(), nullable=False),  # UTC
        sa.Column("file_format", sa.Text(), nullable=False, server_default="xlsx"),
        # staff members, each sent their own file under their own rights
        sa.Column("recipients", ARRAY(UUID(as_uuid=True)), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_run_at", sa.DateTime(timezone=True)),
        sa.Column("last_result", JSONB()),  # files asked for, recipients left out and why
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint(
            "frequency IN ('daily', 'weekly', 'monthly')", name="report_schedules_frequency_check"
        ),
        sa.CheckConstraint(
            "(frequency = 'weekly') = (weekday IS NOT NULL) AND (weekday IS NULL OR weekday "
            "BETWEEN 0 AND 6)",
            name="report_schedules_weekday_check",
        ),
        sa.CheckConstraint(
            "(frequency = 'monthly') = (month_day IS NOT NULL) AND (month_day IS NULL OR "
            "month_day BETWEEN 1 AND 28)",
            name="report_schedules_month_day_check",
        ),
        sa.CheckConstraint("hour BETWEEN 0 AND 23", name="report_schedules_hour_check"),
        sa.CheckConstraint(
            "file_format IN ('csv', 'xlsx', 'pdf')", name="report_schedules_format_check"
        ),
        sa.CheckConstraint(
            "cardinality(recipients) BETWEEN 1 AND 20", name="report_schedules_recipients_check"
        ),
    )
    op.create_index("report_schedules_owner_idx", "report_schedules", ["owner_id"])
    op.create_index(
        "report_schedules_due_idx",
        "report_schedules",
        ["next_run_at"],
        postgresql_where=sa.text("active"),
    )
    op.add_column(
        "export_jobs",
        sa.Column(
            "schedule_id",
            UUID(as_uuid=True),
            sa.ForeignKey("report_schedules.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.create_index(
        "export_jobs_schedule_idx",
        "export_jobs",
        ["schedule_id"],
        postgresql_where=sa.text("schedule_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_column("export_jobs", "schedule_id")
    op.drop_table("report_schedules")
