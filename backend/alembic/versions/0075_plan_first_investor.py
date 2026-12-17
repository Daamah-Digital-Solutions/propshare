"""0075 — who started an installment plan (Control Center P6-1; K-03, K-12, K-21, K-23).

``installment_plans.investor_id`` is the plan's holder today: a plan sold whole on the secondary
market, handed to a liquidity provider or sent to another member changes it. A sale is the
person who started the plan, so ``first_investor_id`` keeps that person for good:

* new plans: filled from ``investor_id`` by a trigger when the row is written (a part taken out
  of a plan is a plan of its own, started by the person who took it);
* plans already there: the seller of the first trade, or the person the plan was handed over
  from, if it ever changed hands (a plan sold whole before 0042 left ``holder_since`` empty:
  its trade tells); else today's holder.
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

from alembic import op

revision = "0075"
down_revision = "0074"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '15s'")
    op.add_column(
        "installment_plans",
        sa.Column("first_investor_id", UUID(as_uuid=True), sa.ForeignKey("users.id")),
    )
    op.execute(
        "UPDATE installment_plans ip SET first_investor_id = coalesce("
        " (SELECT e.who FROM ("
        "  SELECT CASE WHEN a.after ->> 'from_user_id' ~* '^[0-9a-f-]{36}$'"
        "  THEN (a.after ->> 'from_user_id')::uuid END AS who, a.created_at AS at"
        "  FROM audit_log a WHERE a.action = 'installment.plan.handed_over'"
        "  AND a.entity_id = ip.id::text"
        "  UNION ALL"
        "  SELECT t.seller_id, t.created_at FROM secondary_trades t WHERE t.plan_id = ip.id"
        # the sale that made a part (0042: the trade is dated at its transaction's start, the
        # part a moment later) was the buyer's start of it: its seller held the plan the part
        # came from, not the part; a later sale of the part is dated after the part
        "  AND NOT (ip.parent_plan_id IS NOT NULL AND t.created_at <= ip.created_at)"
        " ) e WHERE e.who IS NOT NULL ORDER BY e.at LIMIT 1),"
        " ip.investor_id)"
    )
    op.execute(
        "UPDATE installment_plans SET first_investor_id = investor_id"
        " WHERE first_investor_id IS NULL"
    )
    op.execute(
        "CREATE FUNCTION installment_plans_first_investor() RETURNS trigger"
        " LANGUAGE plpgsql AS $$ BEGIN"
        " IF NEW.first_investor_id IS NULL THEN NEW.first_investor_id := NEW.investor_id; END IF;"
        " RETURN NEW; END $$"
    )
    op.execute(
        "CREATE TRIGGER installment_plans_first_investor BEFORE INSERT ON installment_plans"
        " FOR EACH ROW EXECUTE FUNCTION installment_plans_first_investor()"
    )
    op.alter_column("installment_plans", "first_investor_id", nullable=False)
    op.create_index(
        "ix_installment_plans_first_investor_id", "installment_plans", ["first_investor_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_installment_plans_first_investor_id", table_name="installment_plans")
    op.execute("DROP TRIGGER installment_plans_first_investor ON installment_plans")
    op.execute("DROP FUNCTION installment_plans_first_investor()")
    op.drop_column("installment_plans", "first_investor_id")
