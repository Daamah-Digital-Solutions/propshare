"""0057 — where each broker commission stands (Control Center DF-09).

``broker_commissions`` gets ``status`` (accrued / approved / paid), ``approved_at`` /
``approved_by`` and ``paid_at``. The owner decided (2026-12-09) that a commission keeps going
to the broker's wallet the moment it is earned, so every commission is ``paid`` when it is
written: approved automatically (``approved_by`` empty) and paid at the time of its wallet
entry. ``accrued`` and ``approved`` are there for the day a commission waits for staff.

Backfill: every existing commission was credited when it was written, so it is ``paid``, at
the time of its wallet entry (or of the commission itself when the entry is not linked).
No currency column: every amount is USD (Q-06).
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0057"
down_revision = "0056"
branch_labels = None
depends_on = None

BACKFILL = """
UPDATE broker_commissions c
   SET status = 'paid',
       approved_at = c.created_at,
       paid_at = coalesce(
           (SELECT t.created_at FROM transactions t WHERE t.id = c.transaction_id),
           (SELECT t.created_at FROM transactions t
             WHERE t.source_type = 'broker_commission' AND t.source_id = c.id),
           c.created_at)
"""


STATUS_TIMES = (
    "(status = 'accrued' AND approved_at IS NULL AND paid_at IS NULL)"
    " OR (status = 'approved' AND approved_at IS NOT NULL AND paid_at IS NULL)"
    " OR (status = 'paid' AND approved_at IS NOT NULL AND paid_at IS NOT NULL)"
)


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '15s'")
    op.add_column(
        "broker_commissions",
        sa.Column("status", sa.Text(), nullable=False, server_default="paid"),
    )
    # a commission is written paid, so by default it was approved and paid when written
    op.add_column(
        "broker_commissions",
        sa.Column(
            "approved_at", sa.DateTime(timezone=True), nullable=True, server_default=sa.func.now()
        ),
    )
    op.add_column(
        "broker_commissions",
        sa.Column(
            "approved_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.add_column(
        "broker_commissions",
        sa.Column(
            "paid_at", sa.DateTime(timezone=True), nullable=True, server_default=sa.func.now()
        ),
    )
    op.execute(BACKFILL)
    op.create_check_constraint(
        "broker_commissions_status",
        "broker_commissions",
        "status IN ('accrued', 'approved', 'paid')",
    )
    # each stage carries exactly its own times: an accrued commission has neither, an approved
    # one its approval only, a paid one both (so "accrued" with the default times is refused)
    op.create_check_constraint(
        "broker_commissions_status_times", "broker_commissions", STATUS_TIMES
    )
    op.create_index("ix_broker_commissions_status", "broker_commissions", ["status"])


def downgrade() -> None:
    op.drop_index("ix_broker_commissions_status", table_name="broker_commissions")
    op.drop_constraint("broker_commissions_status_times", "broker_commissions")
    op.drop_constraint("broker_commissions_status", "broker_commissions")
    op.drop_column("broker_commissions", "paid_at")
    op.drop_column("broker_commissions", "approved_by")
    op.drop_column("broker_commissions", "approved_at")
    op.drop_column("broker_commissions", "status")
