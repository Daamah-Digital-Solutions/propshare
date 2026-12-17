"""0072 — data quality (Control Center S-51, R-24; REQ-108).

The data quality page runs a fixed set of checks (missing fields, duplicate records, records
not linked to the event behind them). Two tables keep what the checks alone cannot:

* ``data_quality_counts``: how many records each check found, once a day, so the page shows
  whether a problem is shrinking after it was corrected;
* ``data_corrections``: each correction a member of staff records against a flagged record:
  what was changed, from what to what, why, by whom and when, and the reports whose figures
  it touches. ``fixed_at`` is set the first time the check no longer finds the record.

The corrections themselves are made where the record is kept (its file, its own desk), with
that place's rules and audit; this log follows them and their effect on the reports.
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ARRAY, UUID

from alembic import op

revision = "0072"
down_revision = "0071"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '15s'")
    op.create_table(
        "data_quality_counts",
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("check_key", sa.Text(), nullable=False),
        sa.Column("count", sa.Integer(), nullable=False),
        sa.Column(
            "counted_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.PrimaryKeyConstraint("day", "check_key", name="data_quality_counts_pkey"),
    )
    op.create_table(
        "data_corrections",
        sa.Column(
            "id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")
        ),
        sa.Column("check_key", sa.Text(), nullable=False),
        sa.Column("record_id", sa.Text(), nullable=False),
        sa.Column("field", sa.Text(), nullable=False),
        sa.Column("before", sa.Text()),
        sa.Column("after", sa.Text()),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("reports", ARRAY(sa.Text()), nullable=False, server_default="{}"),
        sa.Column(
            "corrected_by",
            UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
        ),
        sa.Column(
            "corrected_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("fixed_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("length(reason) between 1 and 1000", name="data_corrections_reason"),
    )
    op.create_index("data_corrections_check_idx", "data_corrections", ["check_key", "record_id"])
    op.create_index(
        "data_corrections_open_idx",
        "data_corrections",
        ["check_key"],
        postgresql_where=sa.text("fixed_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("data_corrections_open_idx", table_name="data_corrections")
    op.drop_index("data_corrections_check_idx", table_name="data_corrections")
    op.drop_table("data_corrections")
    op.drop_table("data_quality_counts")
