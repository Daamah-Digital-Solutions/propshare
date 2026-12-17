"""0070 — the report builder's saved templates (Control Center DF-19, S-47; REQ-101).

A member of staff builds a report from one of the library's datasets: its columns, its period
and filters, conditions on the values, and grouping with totals. The choices are kept as a
template (``report_templates.spec``) that is run again with the same result; a template
shared with the team is run by each person under their own rights.

A download of a built report is a background job like any other; the job keeps the choices it
was built with (``export_jobs.build``) so it is prepared, and asked for again, exactly so.
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID

from alembic import op

revision = "0070"
down_revision = "0069"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '15s'")
    op.create_table(
        "report_templates",
        sa.Column(
            "id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")
        ),
        sa.Column(
            "owner_id",
            UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("dataset", sa.Text(), nullable=False),  # the library report it is built on
        sa.Column("spec", JSONB(), nullable=False),  # the choices, as the builder checks them
        sa.Column("shared", sa.Boolean(), nullable=False, server_default=sa.false()),
        # the kinds of data the owner saw unmasked when saving: a colleague is shown a shared
        # template (its condition values) only when their role sees them all too
        sa.Column("sees", ARRAY(sa.Text()), nullable=False, server_default="{}"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint(
            "length(btrim(name)) BETWEEN 1 AND 120", name="report_templates_name_check"
        ),
    )
    op.create_index(
        "report_templates_owner_name_key",
        "report_templates",
        ["owner_id", sa.text("lower(name)")],
        unique=True,
    )
    op.create_index(
        "report_templates_shared_idx",
        "report_templates",
        ["updated_at"],
        postgresql_where=sa.text("shared"),
    )
    op.add_column("export_jobs", sa.Column("build", JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("export_jobs", "build")
    op.drop_table("report_templates")
