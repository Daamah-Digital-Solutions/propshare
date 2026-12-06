"""0050 — each distribution line keeps the wallet entry that paid it.

``distribution_items.transaction_id`` was always left empty: the run credited the wallet but
never stored the entry it wrote. The run now stores it; this fills the lines already paid, from
the one ``return`` entry each investor got for that distribution (its ``reference_id`` is the
distribution). A line is filled only when exactly one such entry exists. Data only.
"""

from __future__ import annotations

from alembic import op

revision = "0050"
down_revision = "0049"
branch_labels = None
depends_on = None


BACKFILL = """
        UPDATE distribution_items di
           SET transaction_id = t.id
          FROM transactions t
         WHERE di.transaction_id IS NULL
           AND di.net_amount > 0
           AND t.reference_id = di.distribution_id
           AND t.user_id = di.user_id
           AND t.type = 'return'
           AND (SELECT count(*) FROM transactions t2
                 WHERE t2.reference_id = di.distribution_id
                   AND t2.user_id = di.user_id
                   AND t2.type = 'return') = 1
"""


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '15s'")
    op.execute(BACKFILL)


def downgrade() -> None:
    # the links are facts read from the ledger; nothing to undo
    pass
