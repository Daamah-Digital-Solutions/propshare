"""0049 — funding and investors entered by the admin for a listing.

Client (2026-12-03): units sold or reserved outside the platform before the listing went live
are entered on the Listing Editor as a funding percentage (0-100) and a number of investors.
Both are optional (0 when left blank). A listing shows the larger of what was entered and what
the platform counts itself, as on Capimax BRX. Additive; raw SQL like 0029-0048.
"""

from __future__ import annotations

from alembic import op

revision = "0049"
down_revision = "0048"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '15s'")
    op.execute("""
        ALTER TABLE properties
            ADD COLUMN IF NOT EXISTS entered_funded_pct NUMERIC(5, 2) NOT NULL DEFAULT 0,
            ADD COLUMN IF NOT EXISTS entered_investors INTEGER NOT NULL DEFAULT 0
    """)
    op.execute("""
        DO $$ BEGIN
            ALTER TABLE properties ADD CONSTRAINT properties_entered_funded_pct_check
                CHECK (entered_funded_pct >= 0 AND entered_funded_pct <= 100);
        EXCEPTION WHEN duplicate_object THEN NULL; END $$
    """)
    op.execute("""
        DO $$ BEGIN
            ALTER TABLE properties ADD CONSTRAINT properties_entered_investors_check
                CHECK (entered_investors >= 0);
        EXCEPTION WHEN duplicate_object THEN NULL; END $$
    """)


def downgrade() -> None:
    op.execute(
        "ALTER TABLE properties DROP CONSTRAINT IF EXISTS properties_entered_investors_check"
    )
    op.execute(
        "ALTER TABLE properties DROP CONSTRAINT IF EXISTS properties_entered_funded_pct_check"
    )
    op.execute("ALTER TABLE properties DROP COLUMN IF EXISTS entered_investors")
    op.execute("ALTER TABLE properties DROP COLUMN IF EXISTS entered_funded_pct")
