"""0063 — each withdrawal linked to the saved payout account it was paid to (Control Center DF-20).

A manual withdrawal copies the member's saved bank account or crypto wallet onto itself
(``destination``) when it is asked for; the copy stays what the team pays to. It now also keeps
WHICH saved record that was:

* ``bank_account_id`` -> ``user_bank_accounts`` and ``crypto_wallet_id`` -> ``user_crypto_wallets``
  (``ON DELETE SET NULL``: a member may delete a saved account; the copy on the withdrawal stays);
  at most one of the two.
* Backfill (manual withdrawals only, the only ones that ever copied a saved account): the
  member's own saved record whose details are the copy's (bank: IBAN and account number;
  crypto: address, and network when the copy has one), only when exactly one matches.
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0063"
down_revision = "0062"
branch_labels = None
depends_on = None

_BANK_MATCH = """
  FROM user_bank_accounts a
 WHERE a.user_id = w.user_id
   AND coalesce(a.iban, '') = coalesce(w.destination ->> 'iban', '')
   AND coalesce(a.account_number, '') = coalesce(w.destination ->> 'account_number', '')
"""
_WALLET_MATCH = """
  FROM user_crypto_wallets c
 WHERE c.user_id = w.user_id
   AND c.address = w.destination ->> 'address'
   AND (coalesce(w.destination ->> 'network', '') = '' OR c.network = w.destination ->> 'network')
"""

BACKFILL = (
    f"""
UPDATE withdrawals w SET bank_account_id = (SELECT a.id {_BANK_MATCH})
 WHERE w.bank_account_id IS NULL AND w.crypto_wallet_id IS NULL
   AND w.provider = 'manual' AND w.method = 'bank' AND w.destination ->> 'type' = 'bank'
   AND (SELECT count(*) {_BANK_MATCH}) = 1
""",
    f"""
UPDATE withdrawals w SET crypto_wallet_id = (SELECT c.id {_WALLET_MATCH})
 WHERE w.bank_account_id IS NULL AND w.crypto_wallet_id IS NULL
   AND w.provider = 'manual' AND w.method = 'crypto'
   AND coalesce(w.destination ->> 'address', '') <> ''
   AND (SELECT count(*) {_WALLET_MATCH}) = 1
""",
)


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '15s'")
    op.add_column(
        "withdrawals",
        sa.Column(
            "bank_account_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("user_bank_accounts.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.add_column(
        "withdrawals",
        sa.Column(
            "crypto_wallet_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("user_crypto_wallets.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    for sql in BACKFILL:
        op.execute(sql)
    op.create_check_constraint(
        "withdrawals_one_payout_account",
        "withdrawals",
        "bank_account_id IS NULL OR crypto_wallet_id IS NULL",
    )
    op.create_index("ix_withdrawals_bank_account_id", "withdrawals", ["bank_account_id"])
    op.create_index("ix_withdrawals_crypto_wallet_id", "withdrawals", ["crypto_wallet_id"])


def downgrade() -> None:
    op.drop_index("ix_withdrawals_crypto_wallet_id", table_name="withdrawals")
    op.drop_index("ix_withdrawals_bank_account_id", table_name="withdrawals")
    op.drop_constraint("withdrawals_one_payout_account", "withdrawals")
    op.drop_column("withdrawals", "crypto_wallet_id")
    op.drop_column("withdrawals", "bank_account_id")
