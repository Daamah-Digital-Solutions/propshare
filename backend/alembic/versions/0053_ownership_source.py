"""0053 — the event behind every unit movement (Control Center DF-04).

``ownership_ledger.source_type`` / ``source_id`` name the one event that moved the units, with
the same vocabulary as the wallet entries (``app.core.sources``): a purchase, a paid
installment, a secondary trade, a liquidity-provider position, a transfer, a gift, a family
or an estate transfer. A reinvestment has no event row of its own, so its row names itself.
``ref_id`` keeps its 0035 meaning. From now on a row without a known source is refused
(``app.models.investments``).

Older rows are filled where the data tells it without doubt, and a row is only filled when
exactly one event matches it:
  * a purchase: its ``investment_id``;
  * family / estate / person-to-person transfers: their ``ref_id`` (0035), by reason;
  * reinvestments: the row itself;
  * secondary trades and liquidity-provider positions: same property, written in the same
    database transaction (``now()`` is one value per transaction, so ``created_at`` is equal);
  * gifts: the gift whose giver / recipient, property and units it is, materialized within a
    minute of the row;
  * installments: the paid installment of that property and units whose wallet entry was
    written with the row, or, when nothing was charged to the wallet (a card / crypto / Nova
    down payment), the holder's installment of that property and units paid within a minute.
    Rows with a twin (same holder, property, moment and units), rows whose plan was split or
    handed over since, and the rounding remainder vested at handover are not filled: nothing
    tells them apart for certain.
Anything else (rows from before these events were recorded, seed data) stays NULL and reads
"not known".
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0053"
down_revision = "0052"
branch_labels = None
depends_on = None


def _fill(source_type: str, candidates: str) -> str:
    """Fill the rows that ``candidates`` (``SELECT lid, sid``) matches to exactly one event."""
    return f"""
        WITH c AS ({candidates}),
             u AS (SELECT lid, (array_agg(sid))[1] AS sid FROM c
                    GROUP BY lid HAVING count(DISTINCT sid) = 1)
        UPDATE ownership_ledger l
           SET source_type = '{source_type}', source_id = u.sid
          FROM u
         WHERE l.id = u.lid AND l.source_type IS NULL
    """


_OPEN = "FROM ownership_ledger l"
_FREE = "l.source_type IS NULL"
# no other vest row of that holder, property, moment and size: such twins (installments of
# one run that vest the same units) cannot be told apart, so they stay NULL
_ALONE = (
    "NOT EXISTS (SELECT 1 FROM ownership_ledger o WHERE o.id <> l.id"
    " AND o.reason = 'installment_vest' AND o.user_id = l.user_id"
    " AND o.property_id = l.property_id AND o.created_at = l.created_at AND o.units = l.units)"
)
# a payment whose plan was split after it was paid no longer carries the units it vested
_UNSPLIT = (
    "NOT EXISTS (SELECT 1 FROM installment_plans c"
    " WHERE c.parent_plan_id = p.id AND c.created_at > x.paid_at)"
)

BACKFILL = [
    _fill(
        "investment",
        f"SELECT l.id lid, x.id sid {_OPEN} JOIN investments x ON x.id = l.investment_id"
        f" WHERE l.reason = 'purchase' AND {_FREE}",
    ),
    *[
        _fill(
            source,
            f"SELECT l.id lid, x.id sid {_OPEN} JOIN {table} x ON x.id = l.ref_id"
            f" WHERE l.reason IN ({reasons}) AND {_FREE}",
        )
        for source, table, reasons in [
            ("family_transfer", "family_transfers", "'family_transfer_out', 'family_transfer_in'"),
            ("estate_transfer", "estate_transfers", "'estate_transfer_out', 'estate_transfer_in'"),
            ("transfer", "transfers", "'transfer_out', 'transfer_in'"),
        ]
    ],
    _fill(
        "ownership_ledger",
        f"SELECT l.id lid, l.id sid {_OPEN}"
        f" WHERE l.reason IN ('reinvest', 'family_reinvest') AND {_FREE}",
    ),
    _fill(
        "secondary_trade",
        f"SELECT l.id lid, x.id sid {_OPEN} JOIN secondary_trades x"
        " ON x.property_id = l.property_id AND x.created_at = l.created_at"
        " AND l.user_id IN (x.buyer_id, x.seller_id)"
        f" WHERE l.reason IN ('secondary_sale', 'secondary_purchase') AND {_FREE}",
    ),
    _fill(
        "lp_position",
        f"SELECT l.id lid, x.id sid {_OPEN} JOIN lp_positions x"
        " ON x.property_id = l.property_id AND x.created_at = l.created_at"
        f" WHERE l.reason IN ('lp_buyback', 'lp_acquire') AND {_FREE}",
    ),
    _fill(
        "scheduled_gift",
        f"SELECT l.id lid, x.id sid {_OPEN} JOIN scheduled_gifts x"
        " ON x.property_id = l.property_id AND x.asset_type = 'property_shares'"
        " AND abs(extract(epoch FROM x.materialized_at - l.created_at)) < 60"
        " AND ((l.reason = 'gift_transfer_out' AND x.giver_id = l.user_id AND x.units = -l.units)"
        "   OR (l.reason = 'gift_transfer_in' AND x.recipient_user_id = l.user_id"
        "       AND x.units = l.units))"
        f" WHERE {_FREE}",
    ),
    # installments: the wallet entry written with the row (0052 gave it its installment) ...
    _fill(
        "installment_payment",
        f"SELECT l.id lid, x.id sid {_OPEN} JOIN transactions t"
        " ON t.source_type = 'installment_payment' AND t.type = 'investment'"
        " AND t.user_id = l.user_id AND t.created_at = l.created_at"
        " JOIN installment_payments x ON x.id = t.source_id AND x.vest_units = l.units"
        " JOIN installment_plans p ON p.id = x.plan_id AND p.property_id = l.property_id"
        f" WHERE l.reason = 'installment_vest' AND {_FREE} AND {_ALONE} AND {_UNSPLIT}",
    ),
    # ... nothing charged to the wallet: the holder's installment of that property paid in
    # that minute
    _fill(
        "installment_payment",
        f"SELECT l.id lid, x.id sid {_OPEN} JOIN installment_payments x"
        " ON x.status = 'paid' AND x.vest_units = l.units"
        " AND abs(extract(epoch FROM x.paid_at - l.created_at)) < 60"
        " JOIN installment_plans p ON p.id = x.plan_id AND p.property_id = l.property_id"
        " AND p.investor_id = l.user_id"
        # paid by the holder: not before a hand-over, nor copied into a part's own plan
        " AND (p.holder_since IS NULL OR x.paid_at >= p.holder_since)"
        f" WHERE l.reason = 'installment_vest' AND {_FREE} AND {_ALONE} AND {_UNSPLIT}",
    ),
]


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '15s'")
    op.add_column("ownership_ledger", sa.Column("source_type", sa.Text(), nullable=True))
    op.add_column(
        "ownership_ledger", sa.Column("source_id", postgresql.UUID(as_uuid=True), nullable=True)
    )
    for sql in BACKFILL:
        op.execute(sql)
    op.create_check_constraint(
        "ownership_ledger_source_pair",
        "ownership_ledger",
        "(source_type IS NULL) = (source_id IS NULL)",
    )
    op.create_index("ix_ownership_ledger_source", "ownership_ledger", ["source_type", "source_id"])


def downgrade() -> None:
    op.drop_index("ix_ownership_ledger_source", table_name="ownership_ledger")
    op.drop_constraint("ownership_ledger_source_pair", "ownership_ledger", type_="check")
    op.drop_column("ownership_ledger", "source_id")
    op.drop_column("ownership_ledger", "source_type")
