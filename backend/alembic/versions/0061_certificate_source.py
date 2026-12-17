"""0061 — the event behind each investment certificate (Control Center DF-14).

A certificate states a holder's units in a property at the moment it is issued. It now names
the last unit movement of that holding before it (``ledger_entry_id`` -> ``ownership_ledger``)
and that movement's source (``source_type`` / ``source_id``, the DF-04 vocabulary: the
purchase, the secondary trade, the gift, the transfer...). Written when the certificate is
issued (``certificate_service.current_certificate``).

Backfill: the holding's last movement recorded at or before ``issued_at`` (ties broken the same
way the app breaks them: the latest ``created_at``, then the highest id).
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0061"
down_revision = "0060"
branch_labels = None
depends_on = None

BACKFILL = (
    """
UPDATE investment_certificates c
   SET ledger_entry_id = (
        SELECT o.id FROM ownership_ledger o
         WHERE o.user_id = c.user_id AND o.property_id = c.property_id
           AND o.created_at <= c.issued_at
         ORDER BY o.created_at DESC, o.id DESC
         LIMIT 1)
 WHERE c.ledger_entry_id IS NULL
""",
    """
UPDATE investment_certificates c
   SET source_type = o.source_type, source_id = o.source_id
  FROM ownership_ledger o
 WHERE o.id = c.ledger_entry_id AND c.source_type IS NULL AND c.source_id IS NULL
""",
)


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '15s'")
    op.add_column(
        "investment_certificates",
        sa.Column(
            "ledger_entry_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("ownership_ledger.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.add_column("investment_certificates", sa.Column("source_type", sa.Text(), nullable=True))
    op.add_column(
        "investment_certificates",
        sa.Column("source_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    for sql in BACKFILL:
        op.execute(sql)


def downgrade() -> None:
    op.drop_column("investment_certificates", "source_id")
    op.drop_column("investment_certificates", "source_type")
    op.drop_column("investment_certificates", "ledger_entry_id")
