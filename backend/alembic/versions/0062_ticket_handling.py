"""0062 — what a ticket is about and how it was handled (Control Center DF-16).

``support_tickets`` gets:

* ``linked_type`` / ``linked_id`` / ``linked_ref``: the record the ticket is about (a payment,
  a withdrawal, an installment, a reconciliation check by name...). Backfilled from the ids an
  operational case keeps in ``context``; written by ``ops_case_service`` from now on.
* ``assigned_at``, beside the ``assigned_to`` that existed but was never used: staff assign a
  ticket (``ticket_service.assign``).
* ``action_taken`` and ``outcome`` (fixed / no_action_needed / refunded / reversed / duplicate /
  other): what the person who handled it did, recorded when it is resolved or closed.
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0062"
down_revision = "0061"
branch_labels = None
depends_on = None

OUTCOMES = ("fixed", "no_action_needed", "refunded", "reversed", "duplicate", "other")

# (context key, linked_type): the ids an operational case has kept in its context
_LINKS = (
    ("payment_id", "payment"),
    ("withdrawal_id", "withdrawal"),
    ("installment_payment_id", "installment_payment"),
)

BACKFILL = tuple(
    f"""
UPDATE support_tickets SET linked_type = '{kind}', linked_id = (context ->> '{key}')::uuid
 WHERE linked_type IS NULL
   AND context ->> '{key}' ~ '^[0-9a-fA-F]{{8}}-([0-9a-fA-F]{{4}}-){{3}}[0-9a-fA-F]{{12}}$'
"""
    for key, kind in _LINKS
) + (
    """
UPDATE support_tickets SET linked_type = 'reconciliation_check', linked_ref = context ->> 'check'
 WHERE linked_type IS NULL AND kind = 'ops_case' AND coalesce(context ->> 'check', '') <> ''
""",
)


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '15s'")
    op.add_column("support_tickets", sa.Column("linked_type", sa.Text(), nullable=True))
    op.add_column(
        "support_tickets", sa.Column("linked_id", postgresql.UUID(as_uuid=True), nullable=True)
    )
    op.add_column("support_tickets", sa.Column("linked_ref", sa.Text(), nullable=True))
    op.add_column(
        "support_tickets", sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("support_tickets", sa.Column("action_taken", sa.Text(), nullable=True))
    op.add_column("support_tickets", sa.Column("outcome", sa.Text(), nullable=True))
    for sql in BACKFILL:
        op.execute(sql)
    # nothing set assigned_to before, but a hand edit must not stop the rule below
    op.execute(
        "UPDATE support_tickets SET assigned_at = updated_at "
        "WHERE assigned_to IS NOT NULL AND assigned_at IS NULL"
    )
    op.create_check_constraint(
        "support_tickets_outcome",
        "support_tickets",
        "outcome IS NULL OR outcome IN (" + ", ".join(f"'{o}'" for o in OUTCOMES) + ")",
    )
    op.create_check_constraint(
        "support_tickets_assigned",
        "support_tickets",
        # one way only: deleting a user clears assigned_to (ON DELETE SET NULL) and keeps the time
        "assigned_to IS NULL OR assigned_at IS NOT NULL",
    )
    op.create_index("ix_support_tickets_linked", "support_tickets", ["linked_type", "linked_id"])
    # the hourly sweep looks cases up by the prefix of their key
    op.execute(
        "CREATE INDEX ix_support_tickets_case_key ON support_tickets "
        "((context ->> 'case_key') text_pattern_ops) WHERE kind = 'ops_case'"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_support_tickets_case_key")
    op.drop_index("ix_support_tickets_linked", table_name="support_tickets")
    op.drop_constraint("support_tickets_assigned", "support_tickets")
    op.drop_constraint("support_tickets_outcome", "support_tickets")
    for column in ("outcome", "action_taken", "assigned_at", "linked_ref", "linked_id"):
        op.drop_column("support_tickets", column)
    op.drop_column("support_tickets", "linked_type")
