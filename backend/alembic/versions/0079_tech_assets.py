"""0079 — technical assets, subscriptions and renewals (client letter 2026-12-15, R3: AST-1 … AST-8).

* ``tech_assets``    a domain, server, hosting, database, storage, backup, email, software,
                     development work, AI service, certificate or licence (AST-): what it is,
                     who provides it, which platforms use it and how critical it is (AST-1); whose
                     account it is, who looks after it, who administers it, the provider's
                     contact and the management link (AST-2); the subscription or contract, its
                     dates, billing cycle, cost and auto-renewal (AST-3); its state (AST-4); the
                     backup's custodian, place, frequency and last restore test (AST-8). Secrets
                     are never kept: only where they are kept (vault + reference) and who may
                     open them (AST-SEC).
* ``tech_renewals``  each renewal (RNW-): due date, amount, who follows it up, the alerts sent
                     before it (30 / 15 / 7 days, settable), done or cancelled before renewing,
                     and the expense its invoice became (AST-6, AST-7)
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, UUID

from alembic import op

revision = "0079"
down_revision = "0078"
branch_labels = None
depends_on = None


def _list(name: str) -> sa.Column:
    return sa.Column(name, UUID(as_uuid=True), sa.ForeignKey("cc_lists.id"))


def _who(name: str) -> sa.Column:
    return sa.Column(name, UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"))


def _in(col: str, values: tuple[str, ...]) -> str:
    return f"{col} IN (" + ", ".join(f"'{v}'" for v in values) + ")"


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '15s'")
    op.execute("CREATE SEQUENCE cc_asset_ref")
    op.execute("CREATE SEQUENCE cc_renewal_ref")
    op.create_table(
        "tech_assets",
        sa.Column(
            "id", UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()
        ),
        sa.Column(
            "ref",
            sa.Text(),
            nullable=False,
            unique=True,
            server_default=sa.text("'AST-' || lpad(nextval('cc_asset_ref')::text, 6, '0')"),
        ),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text()),
        _list("category_id"),
        sa.Column("provider_id", UUID(as_uuid=True), sa.ForeignKey("providers.id")),
        sa.Column("platform_ids", JSONB(), nullable=False, server_default="[]"),
        sa.Column("criticality", sa.Text(), nullable=False, server_default="medium"),
        _list("entity_id"),  # the company that holds the account or subscription
        sa.Column("owner_id", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("administrators", sa.Text()),  # who holds admin rights on it
        sa.Column("provider_contact", sa.Text()),
        sa.Column("admin_url", sa.Text()),
        sa.Column("subscription_no", sa.Text()),
        sa.Column("start_date", sa.Date()),
        sa.Column("end_date", sa.Date()),
        sa.Column("renewal_date", sa.Date()),
        sa.Column("billing_cycle", sa.Text(), nullable=False, server_default="yearly"),
        sa.Column("currency", sa.String(3), nullable=False, server_default="USD"),
        sa.Column("cost", sa.Numeric(18, 2), nullable=False, server_default="0"),
        sa.Column("auto_renew", sa.Boolean(), nullable=False, server_default="false"),
        # active / suspended / cancelled; "due for renewal" is read from the renewal date
        sa.Column("status", sa.Text(), nullable=False, server_default="active"),
        sa.Column("secret_vault", sa.Text()),
        sa.Column("secret_ref", sa.Text()),
        sa.Column("secret_holders", sa.Text()),
        sa.Column("backup_owner", sa.Text()),
        sa.Column("backup_location", sa.Text()),
        sa.Column("backup_frequency", sa.Text()),
        sa.Column("last_restore_test", sa.Date()),
        sa.Column("last_restore_result", sa.Text()),
        sa.Column("alert_days", JSONB()),  # NULL: the default days in cc_settings
        sa.Column("notes", sa.Text()),
        _who("created_by"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint("btrim(name) <> ''", name="tech_assets_named"),
        sa.CheckConstraint(
            _in("criticality", ("critical", "high", "medium", "low")),
            name="tech_assets_criticality",
        ),
        sa.CheckConstraint(
            _in("billing_cycle", ("monthly", "quarterly", "yearly", "one_time", "usage", "free")),
            name="tech_assets_cycle",
        ),
        sa.CheckConstraint(
            _in("status", ("active", "suspended", "cancelled")), name="tech_assets_status"
        ),
        sa.CheckConstraint("cost >= 0", name="tech_assets_cost"),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name="tech_assets_currency"),
    )

    op.create_table(
        "tech_renewals",
        sa.Column(
            "id", UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()
        ),
        sa.Column(
            "ref",
            sa.Text(),
            nullable=False,
            unique=True,
            server_default=sa.text("'RNW-' || lpad(nextval('cc_renewal_ref')::text, 6, '0')"),
        ),
        sa.Column(
            "asset_id",
            UUID(as_uuid=True),
            sa.ForeignKey("tech_assets.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("due_date", sa.Date(), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False, server_default="USD"),
        sa.Column("amount", sa.Numeric(18, 2), nullable=False, server_default="0"),
        sa.Column(
            "assignee_id", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL")
        ),
        # upcoming / done / cancelled (not renewed: cancelled before the date)
        sa.Column("status", sa.Text(), nullable=False, server_default="upcoming"),
        sa.Column("done_at", sa.DateTime(timezone=True)),
        _who("done_by"),
        sa.Column("new_end_date", sa.Date()),
        sa.Column("cancel_reason", sa.Text()),
        sa.Column("expense_id", UUID(as_uuid=True), sa.ForeignKey("expenses.id")),
        # [{"days": 30, "at": "..."}, {"days": 0, ...}]: each alert once
        sa.Column("alerts_sent", JSONB(), nullable=False, server_default="[]"),
        sa.Column("note", sa.Text()),
        _who("created_by"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint(
            _in("status", ("upcoming", "done", "cancelled")), name="tech_renewals_status"
        ),
        sa.CheckConstraint("amount >= 0", name="tech_renewals_amount"),
        sa.CheckConstraint(
            "status <> 'cancelled' OR btrim(coalesce(cancel_reason, '')) <> ''",
            name="tech_renewals_reason",
        ),
    )
    op.create_index("ix_tech_renewals_due", "tech_renewals", ["status", "due_date"])
    op.create_index("ix_tech_renewals_asset", "tech_renewals", ["asset_id"])


def downgrade() -> None:
    op.drop_table("tech_renewals")
    op.drop_table("tech_assets")
    op.execute("DROP SEQUENCE IF EXISTS cc_asset_ref")
    op.execute("DROP SEQUENCE IF EXISTS cc_renewal_ref")
