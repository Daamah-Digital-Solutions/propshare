"""0065 — test data marked once, at its source (Control Center DF-02).

``users.is_test`` and ``properties.is_test``. A payment, withdrawal, investment, wallet entry or
unit movement is test data when its member or its property is: reports read the flag through
them (``test_data_service``), so there is one place to set it and nothing to keep in step.

Backfill: every sample listing (``content.sample`` JSON true: the listings that refuse money,
so nothing real can be on them). A ``demo-`` slug is only a suggestion on the Test data page:
those listings take money, so a person checks them first. No account is marked here either:
the team marks accounts from the same page after the owner confirms them (client answer Q-12).
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0065"
down_revision = "0064"
branch_labels = None
depends_on = None

BACKFILL = """
UPDATE properties SET is_test = true
 WHERE NOT is_test
   AND content -> 'sample' = 'true'::jsonb
"""


def backfill(conn) -> None:
    """The sample listings, without touching their ``updated_at`` (0001 trigger)."""
    conn.execute(sa.text("ALTER TABLE properties DISABLE TRIGGER update_properties_updated_at"))
    conn.execute(sa.text(BACKFILL))
    conn.execute(sa.text("ALTER TABLE properties ENABLE TRIGGER update_properties_updated_at"))


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '15s'")
    op.add_column(
        "users", sa.Column("is_test", sa.Boolean(), nullable=False, server_default="false")
    )
    op.add_column(
        "properties", sa.Column("is_test", sa.Boolean(), nullable=False, server_default="false")
    )
    backfill(op.get_bind())
    op.execute("CREATE INDEX ix_users_is_test ON users (id) WHERE is_test")
    op.execute("CREATE INDEX ix_properties_is_test ON properties (id) WHERE is_test")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_properties_is_test")
    op.execute("DROP INDEX IF EXISTS ix_users_is_test")
    op.drop_column("properties", "is_test")
    op.drop_column("users", "is_test")
