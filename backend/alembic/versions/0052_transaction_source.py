"""0052 — the event behind every wallet entry (Control Center DF-03).

``transactions.source_type`` names the table of the one event that moved the money
(``wallet_service.SOURCES``) and ``source_id`` that row's id. ``reference_id`` keeps its old
meaning: for some flows it points at a listing, a plan, a group or a property, so several
entries share it; the new pair always names the exact event. From now on every credit and
debit must give it (wallet_service refuses one that does not).

Older rows are filled where the data tells it without doubt, and a row is only filled when
exactly one event matches it:
  * by the event's own link to the entry: broker_commissions / distribution_items
    ``transaction_id``;
  * by ``reference_id`` when it is the event's id: withdrawals, payments, investments,
    transfers, scheduled_gifts, estate_transfers, family_members;
  * by ``reference_id`` plus the time of the database transaction (``now()`` is the same for
    every row written in one transaction): secondary_trades (listing), lp_positions (exit
    request), family_transfers / family_return_allocations (group), ownership_ledger
    reinvestments (property and user);
  * installments: the entry "Installment <seq> — ..." of a plan names its paid installment;
    its fee line is the "Installment fee" entry written with it (when one run charged several
    installments of a plan, the one whose fee amount it is).
Anything else (old deposits written without a reference, for instance) stays NULL and reads
"not known".
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0052"
down_revision = "0051"
branch_labels = None
depends_on = None


def _fill(source_type: str, candidates: str) -> str:
    """Fill the rows that ``candidates`` (``SELECT tid, sid``) matches to exactly one event."""
    return f"""
        WITH c AS ({candidates}),
             u AS (SELECT tid, (array_agg(sid))[1] AS sid FROM c
                    GROUP BY tid HAVING count(DISTINCT sid) = 1)
        UPDATE transactions t
           SET source_type = '{source_type}', source_id = u.sid
          FROM u
         WHERE t.id = u.tid AND t.source_type IS NULL
    """


_OPEN = "FROM transactions t"
_FREE = "t.source_type IS NULL"

BACKFILL = [
    # the event row keeps the entry's id
    _fill(
        "broker_commission",
        f"SELECT t.id tid, x.id sid {_OPEN} JOIN broker_commissions x"
        f" ON x.transaction_id = t.id WHERE {_FREE}",
    ),
    _fill(
        "distribution_item",
        f"SELECT t.id tid, x.id sid {_OPEN} JOIN distribution_items x"
        f" ON x.transaction_id = t.id WHERE {_FREE}",
    ),
    # reference_id is the event's own id
    *[
        _fill(
            source,
            f"SELECT t.id tid, x.id sid {_OPEN} JOIN {table} x"
            f" ON x.id = t.reference_id WHERE {_FREE}",
        )
        for source, table in [
            ("withdrawal", "withdrawals"),
            ("payment", "payments"),
            ("investment", "investments"),
            ("transfer", "transfers"),
            ("scheduled_gift", "scheduled_gifts"),
            ("estate_transfer", "estate_transfers"),
            ("family_member", "family_members"),
        ]
    ],
    # reference_id is shared: the event written in the same database transaction
    _fill(
        "secondary_trade",
        f"SELECT t.id tid, x.id sid {_OPEN} JOIN secondary_trades x"
        " ON x.listing_id = t.reference_id AND x.created_at = t.created_at"
        f" AND t.user_id IN (x.buyer_id, x.seller_id) WHERE {_FREE}",
    ),
    _fill(
        "lp_position",
        f"SELECT t.id tid, x.id sid {_OPEN} JOIN lp_positions x"
        " ON x.exit_request_id = t.reference_id AND x.created_at = t.created_at"
        f" WHERE {_FREE}",
    ),
    _fill(
        "family_transfer",
        f"SELECT t.id tid, x.id sid {_OPEN} JOIN family_transfers x"
        " ON x.family_group_id = t.reference_id AND x.created_at = t.created_at"
        f" WHERE t.type = 'fee' AND {_FREE}",
    ),
    _fill(
        "family_return_allocation",
        f"SELECT t.id tid, x.id sid {_OPEN} JOIN family_return_allocations x"
        " ON x.family_group_id = t.reference_id AND x.created_at = t.created_at"
        f" WHERE t.type = 'family_allocation' AND {_FREE}",
    ),
    _fill(
        "ownership_ledger",
        f"SELECT t.id tid, x.id sid {_OPEN} JOIN ownership_ledger x"
        " ON x.property_id = t.reference_id AND x.user_id = t.user_id"
        " AND x.created_at = t.created_at AND x.reason IN ('reinvest', 'family_reinvest')"
        f" WHERE t.type = 'investment' AND {_FREE}",
    ),
    # installments: the base line names its seq ...
    _fill(
        "installment_payment",
        f"SELECT t.id tid, x.id sid {_OPEN} JOIN installment_payments x"
        " ON x.plan_id = t.reference_id AND x.status = 'paid'"
        " AND t.description LIKE 'Installment ' || x.seq || ' %'"
        f" WHERE t.type = 'investment' AND {_FREE}",
    ),
    # ... and its fee line is the one written with it
    _fill(
        "installment_payment",
        f"SELECT t.id tid, b.source_id sid {_OPEN} JOIN transactions b"
        " ON b.reference_id = t.reference_id AND b.user_id = t.user_id"
        " AND b.created_at = t.created_at AND b.source_type = 'installment_payment'"
        f" WHERE t.type = 'fee' AND t.description = 'Installment fee' AND {_FREE}",
    ),
    # ... or, when one run charged several installments of a plan, the one whose fee it is
    _fill(
        "installment_payment",
        f"SELECT t.id tid, x.id sid {_OPEN} JOIN installment_payments x"
        " ON x.plan_id = t.reference_id AND x.status = 'paid' AND x.fee_amount = -t.amount"
        " JOIN transactions b ON b.source_id = x.id AND b.user_id = t.user_id"
        " AND b.created_at = t.created_at AND b.type = 'investment'"
        f" WHERE t.type = 'fee' AND t.description = 'Installment fee' AND {_FREE}",
    ),
]


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '15s'")
    op.add_column("transactions", sa.Column("source_type", sa.Text(), nullable=True))
    op.add_column(
        "transactions", sa.Column("source_id", postgresql.UUID(as_uuid=True), nullable=True)
    )
    for sql in BACKFILL:
        op.execute(sql)
    op.create_check_constraint(
        "transactions_source_pair",
        "transactions",
        "(source_type IS NULL) = (source_id IS NULL)",
    )
    op.create_index("ix_transactions_source", "transactions", ["source_type", "source_id"])


def downgrade() -> None:
    op.drop_index("ix_transactions_source", table_name="transactions")
    op.drop_constraint("transactions_source_pair", "transactions", type_="check")
    op.drop_column("transactions", "source_id")
    op.drop_column("transactions", "source_type")
