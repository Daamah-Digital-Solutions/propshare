"""0055 — every payment-gateway message as it arrived (Control Center DF-06).

``gateway_messages`` keeps each Stripe / NOWPayments webhook (payments and payouts) the moment
it arrives: its body as sent, with SHA-256 and size, the gateway's own id when the body names
one, and what handling it gave (its answer, or the error) and when. Messages from before this
release were never kept; ``payment_events`` / ``payout_events`` still say which events were
handled.
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0055"
down_revision = "0054"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "gateway_messages",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("channel", sa.Text(), nullable=False),
        sa.Column(
            "received_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("body_sha256", sa.Text(), nullable=False),
        sa.Column("body_bytes", sa.Integer(), nullable=False),
        sa.Column("body_truncated", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("event_key", sa.Text(), nullable=True),
        sa.Column("outcome", sa.Text(), nullable=True),
        sa.Column("result", postgresql.JSONB(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("handled_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_gateway_messages_received", "gateway_messages", ["received_at"])
    op.create_index("ix_gateway_messages_event", "gateway_messages", ["provider", "event_key"])


def downgrade() -> None:
    op.drop_table("gateway_messages")
