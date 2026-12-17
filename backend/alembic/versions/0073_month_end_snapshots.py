"""0073 — month-end snapshots (Control Center DF-17, S-52; REQ-110).

A report "as it was at the end of a month" needs figures that today's tables no longer hold.
Once a month, right after a month ends, the cron keeps:

* ``snapshot_holdings``: the units each member held in each property, with the unit price in
  force at that moment;
* ``snapshot_wallet_balances``: each member's wallet balance;
* ``snapshot_installment_arrears``: every installment that was due and not paid.

``snapshot_runs`` has one row per month kept (with the row counts), so a month with nothing to
keep reads 0 and a month never kept reads "not available".

The first cron run after this release keeps the month that ended last (its arrears read as
they are at that run; the snapshot says when it was taken), and every run after it keeps any
month missed since. Holdings and balances of earlier months can still be rebuilt from the unit
and wallet ledgers; arrears cannot (an installment's state at a past date is not recorded), so
the report says "not available".
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

from alembic import op

revision = "0073"
down_revision = "0072"
branch_labels = None
depends_on = None


def _as_of() -> sa.Column:
    return sa.Column(
        "as_of",
        sa.Date(),
        sa.ForeignKey("snapshot_runs.as_of", ondelete="CASCADE"),
        nullable=False,
    )


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '15s'")
    op.create_table(
        "snapshot_runs",
        sa.Column("as_of", sa.Date(), primary_key=True),  # the month's last day
        sa.Column(
            "taken_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("holdings", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("balances", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("arrears", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_table(
        "snapshot_holdings",
        _as_of(),
        sa.Column("user_id", UUID(as_uuid=True), nullable=False),
        sa.Column("property_id", UUID(as_uuid=True), nullable=False),
        sa.Column("units", sa.Integer(), nullable=False),
        sa.Column("unit_price", sa.Numeric(15, 2)),
        sa.PrimaryKeyConstraint("as_of", "user_id", "property_id", name="snapshot_holdings_pkey"),
    )
    op.create_table(
        "snapshot_wallet_balances",
        _as_of(),
        sa.Column("user_id", UUID(as_uuid=True), nullable=False),
        sa.Column("balance", sa.Numeric(15, 2), nullable=False),
        sa.PrimaryKeyConstraint("as_of", "user_id", name="snapshot_wallet_balances_pkey"),
    )
    op.create_table(
        "snapshot_installment_arrears",
        _as_of(),
        sa.Column("payment_id", UUID(as_uuid=True), nullable=False),
        sa.Column("plan_id", UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", UUID(as_uuid=True), nullable=False),
        sa.Column("property_id", UUID(as_uuid=True), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("due_date", sa.Date(), nullable=False),
        sa.Column("amount", sa.Numeric(18, 2), nullable=False),
        sa.PrimaryKeyConstraint("as_of", "payment_id", name="snapshot_installment_arrears_pkey"),
    )


def downgrade() -> None:
    op.drop_table("snapshot_installment_arrears")
    op.drop_table("snapshot_wallet_balances")
    op.drop_table("snapshot_holdings")
    op.drop_table("snapshot_runs")
