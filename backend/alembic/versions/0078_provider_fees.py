"""0078 — service providers' rates and fees (client letter 2026-12-15, phase R2: FEE-1 … FEE-7).

* ``provider_rates``  what was agreed with a provider for a service: per transaction (a percent
                      and / or a fixed amount), per verification, by usage, monthly, yearly or
                      once, and from which date it applies (FEE-2)
* ``provider_fees``   one fee (FEE-): its amount, currency, tax, invoice / due / paid dates and
                      payment state, the operation it came from; for a fee taken from a payment,
                      the gross amount, the fee and the net received, who bore it, and the
                      payment, investor and property it belongs to (FEE-3, FEE-4). A refund, an
                      adjustment or a reversed fee is a row of its own kind (FEE-6).

A fee read from a provider (Stripe), from our own records (NOWPayments, Sumsub estimate) or from
a file keeps the source's own reference; ``provider + source_ref`` is unique, so importing the
same fee twice adds nothing (FEE-5). A fee posted to an expense points to it (``expense_id``) and
is then counted through that expense only (EXP-LINK).
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

from alembic import op

revision = "0078"
down_revision = "0077"
branch_labels = None
depends_on = None

BASES = ("transaction", "verification", "usage", "monthly", "yearly", "one_time")


def _list(name: str) -> sa.Column:
    return sa.Column(name, UUID(as_uuid=True), sa.ForeignKey("cc_lists.id"))


def _who(name: str) -> sa.Column:
    return sa.Column(name, UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"))


def _in(col: str, values: tuple[str, ...]) -> str:
    return f"{col} IN (" + ", ".join(f"'{v}'" for v in values) + ")"


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '15s'")
    op.execute("CREATE SEQUENCE cc_fee_ref")
    op.create_table(
        "provider_rates",
        sa.Column(
            "id", UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()
        ),
        sa.Column(
            "provider_id",
            UUID(as_uuid=True),
            sa.ForeignKey("providers.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("service", sa.Text(), nullable=False),
        sa.Column("basis", sa.Text(), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False, server_default="USD"),
        sa.Column("price", sa.Numeric(18, 4), nullable=False, server_default="0"),  # fixed part
        sa.Column("percent", sa.Numeric(9, 4)),  # per transaction: a share of the amount
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.Column("effective_to", sa.Date()),
        sa.Column("note", sa.Text()),
        _who("created_by"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint(_in("basis", BASES), name="provider_rates_basis"),
        sa.CheckConstraint(
            "price >= 0 AND (percent IS NULL OR percent >= 0)", name="provider_rates_positive"
        ),
        sa.CheckConstraint(
            "effective_to IS NULL OR effective_to >= effective_from", name="provider_rates_dates"
        ),
    )
    op.create_index(
        "ix_provider_rates_provider", "provider_rates", ["provider_id", "effective_from"]
    )

    op.create_table(
        "provider_fees",
        sa.Column(
            "id", UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()
        ),
        sa.Column(
            "ref",
            sa.Text(),
            nullable=False,
            unique=True,
            server_default=sa.text("'FEE-' || lpad(nextval('cc_fee_ref')::text, 6, '0')"),
        ),
        sa.Column("provider_id", UUID(as_uuid=True), sa.ForeignKey("providers.id"), nullable=False),
        sa.Column("service", sa.Text()),
        # fee / refund (given back by the provider) / adjustment / reversal (a fee undone)
        sa.Column("kind", sa.Text(), nullable=False, server_default="fee"),
        sa.Column("basis", sa.Text()),
        _list("platform_id"),
        _list("entity_id"),
        sa.Column("currency", sa.String(3), nullable=False, server_default="USD"),
        sa.Column("amount", sa.Numeric(18, 2), nullable=False),  # the fee before tax
        sa.Column("tax", sa.Numeric(18, 2), nullable=False, server_default="0"),
        sa.Column("total", sa.Numeric(18, 2), nullable=False),
        sa.Column("fx_rate", sa.Numeric(18, 8)),
        sa.Column("fx_date", sa.Date()),
        sa.Column("total_usd", sa.Numeric(18, 2)),
        sa.Column("fee_date", sa.Date(), nullable=False),  # when the fee arose
        sa.Column("invoice_date", sa.Date()),
        sa.Column("due_date", sa.Date()),
        sa.Column("paid_date", sa.Date()),
        # unpaid / paid / deducted (taken by the provider from the money it passed on)
        sa.Column("payment_status", sa.Text(), nullable=False, server_default="unpaid"),
        sa.Column("operation_ref", sa.Text()),  # the provider's reference of the operation
        # a fee taken from a payment: what was paid, and what reached us
        sa.Column("gross_amount", sa.Numeric(18, 2)),
        sa.Column("net_amount", sa.Numeric(18, 2)),
        sa.Column("borne_by", sa.Text(), nullable=False, server_default="platform"),
        sa.Column("payment_id", UUID(as_uuid=True), sa.ForeignKey("payments.id")),
        sa.Column("investor_id", UUID(as_uuid=True), sa.ForeignKey("users.id")),
        sa.Column("property_id", UUID(as_uuid=True), sa.ForeignKey("properties.id")),
        # manual / file / stripe / nowpayments / sumsub_estimate
        sa.Column("source", sa.Text(), nullable=False, server_default="manual"),
        sa.Column("source_ref", sa.Text()),
        # an estimate (Sumsub: verifications x the agreed price) until the invoice is entered
        sa.Column("estimated", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("period_start", sa.Date()),
        sa.Column("period_end", sa.Date()),
        sa.Column("expense_id", UUID(as_uuid=True), sa.ForeignKey("expenses.id")),
        sa.Column("void_reason", sa.Text()),  # entered by mistake: kept, counted nowhere
        sa.Column("notes", sa.Text()),
        _who("created_by"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint(
            _in("kind", ("fee", "refund", "adjustment", "reversal")), name="provider_fees_kind"
        ),
        sa.CheckConstraint("basis IS NULL OR " + _in("basis", BASES), name="provider_fees_basis"),
        sa.CheckConstraint(
            _in("payment_status", ("unpaid", "paid", "deducted")), name="provider_fees_paid"
        ),
        sa.CheckConstraint(
            _in("borne_by", ("platform", "investor", "owner", "shared")), name="provider_fees_borne"
        ),
        sa.CheckConstraint(
            _in("source", ("manual", "file", "stripe", "nowpayments", "sumsub_estimate")),
            name="provider_fees_source",
        ),
        # an adjustment may lower the cost (a negative amount); every other kind is positive and its
        # kind gives the sign (a refund or a reversal lowers the cost)
        sa.CheckConstraint(
            "(amount >= 0 OR kind = 'adjustment') AND tax >= 0 AND total = amount + tax",
            name="provider_fees_total",
        ),
        sa.CheckConstraint(
            "(fx_rate IS NULL) = (total_usd IS NULL)", name="provider_fees_usd_with_rate"
        ),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name="provider_fees_currency"),
    )
    op.create_index(
        "uq_provider_fees_source",
        "provider_fees",
        ["provider_id", "source_ref"],
        unique=True,
        postgresql_where=sa.text("source_ref IS NOT NULL"),
    )
    op.create_index("ix_provider_fees_date", "provider_fees", ["fee_date"])
    op.create_index("ix_provider_fees_payment", "provider_fees", ["payment_id"])
    op.create_index("ix_provider_fees_expense", "provider_fees", ["expense_id"])


def downgrade() -> None:
    op.drop_table("provider_fees")
    op.drop_table("provider_rates")
    op.execute("DROP SEQUENCE IF EXISTS cc_fee_ref")
