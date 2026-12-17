"""0059 — a property's currency, approved value and construction status (Control Center DF-12).

* ``currency``: every amount on the platform is USD (Q-06), so every property is USD.
* ``approved_value`` / ``approved_value_at`` / ``approved_value_by``: empty until the team
  approves a value; until then the listing's own ``total_value`` stands in, marked as such
  (``property_service.approved_value``).
* ``construction_status`` (planned / under_construction / completed / ready), the vocabulary of
  ``projects.stage``: backfilled from the ownership model and the milestones; a new listing
  starts ``ready`` (ready models) or ``planned`` (off-plan), then the team keeps it.
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0059"
down_revision = "0058"
branch_labels = None
depends_on = None

BACKFILL = """
UPDATE properties p
   SET construction_status = CASE
       WHEN p.model IN ('ready-income', 'ready-portfolio') THEN 'ready'
       WHEN EXISTS (SELECT 1 FROM property_milestones m WHERE m.property_id = p.id)
            AND NOT EXISTS (SELECT 1 FROM property_milestones m
                             WHERE m.property_id = p.id AND m.status <> 'completed')
            THEN 'completed'
       WHEN EXISTS (SELECT 1 FROM property_milestones m
                     WHERE m.property_id = p.id AND m.status IN ('in_progress', 'completed'))
            THEN 'under_construction'
       ELSE 'planned'
   END
"""


# properties has a BEFORE UPDATE trigger (0001) that stamps updated_at = now(); a backfill is not
# an edit, so it is switched off around the backfill (same transaction) and every listing keeps
# its own updated_at.


def backfill(conn) -> None:
    conn.execute(sa.text("ALTER TABLE properties DISABLE TRIGGER update_properties_updated_at"))
    conn.execute(sa.text(BACKFILL))
    conn.execute(sa.text("ALTER TABLE properties ENABLE TRIGGER update_properties_updated_at"))


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '15s'")
    op.add_column(
        "properties", sa.Column("currency", sa.Text(), nullable=False, server_default="USD")
    )
    op.add_column("properties", sa.Column("approved_value", sa.Numeric(18, 2), nullable=True))
    op.add_column(
        "properties", sa.Column("approved_value_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "properties",
        sa.Column(
            "approved_value_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.add_column(
        "properties",
        sa.Column("construction_status", sa.Text(), nullable=False, server_default="planned"),
    )
    backfill(op.get_bind())
    op.create_check_constraint("properties_currency", "properties", "currency ~ '^[A-Z]{3}$'")
    op.create_check_constraint(
        "properties_approved_value",
        "properties",
        "(approved_value IS NULL AND approved_value_at IS NULL)"
        " OR (approved_value > 0 AND approved_value_at IS NOT NULL)",
    )
    op.create_check_constraint(
        "properties_construction_status",
        "properties",
        "construction_status IN ('planned', 'under_construction', 'completed', 'ready')",
    )


def downgrade() -> None:
    op.drop_constraint("properties_construction_status", "properties")
    op.drop_constraint("properties_approved_value", "properties")
    op.drop_constraint("properties_currency", "properties")
    op.drop_column("properties", "construction_status")
    op.drop_column("properties", "approved_value_by")
    op.drop_column("properties", "approved_value_at")
    op.drop_column("properties", "approved_value")
    op.drop_column("properties", "currency")
