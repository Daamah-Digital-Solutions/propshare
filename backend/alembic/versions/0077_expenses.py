"""0077 — the expense register (client letter 2026-12-15, phase R1: EXP-1 … EXP-9, EXP-LINK).

* ``expenses``             one expense (EXP-): what, for whom, which platform / entity / department
                           bears it, its amount in its own currency and in USD at a rate kept on
                           the record, its due date and its state:
                           draft -> in_review -> approved -> partly_paid -> paid,
                           or rejected / cancelled with the reason
* ``expense_payments``     each payment of an expense (part or whole): date, amount, method,
                           account and transfer reference; its proof is a file (``cc_files``)
* ``expense_allocations``  a shared expense split over platforms / entities; the parts add up to
                           the expense's total (checked when the expense is submitted)
* ``expense_templates``    a recurring expense: a new draft is made on each due date

Provider fees and renewal invoices are posted to ONE expense (``source`` + ``source_id``), so an
amount is counted once whichever section shows it.
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

from alembic import op

revision = "0077"
down_revision = "0076"
branch_labels = None
depends_on = None

STATES = ("draft", "in_review", "approved", "partly_paid", "paid", "rejected", "cancelled")


def _ref(prefix: str, seq: str) -> sa.TextClause:
    return sa.text(f"'{prefix}-' || lpad(nextval('{seq}')::text, 6, '0')")


def _list(name: str) -> sa.Column:
    return sa.Column(name, UUID(as_uuid=True), sa.ForeignKey("cc_lists.id"))


def _who(name: str) -> sa.Column:
    return sa.Column(name, UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"))


def _money_columns() -> list[sa.Column]:
    return [
        sa.Column("currency", sa.String(3), nullable=False, server_default="USD"),
        sa.Column("amount", sa.Numeric(18, 2), nullable=False),  # before tax
        sa.Column("tax", sa.Numeric(18, 2), nullable=False, server_default="0"),
        sa.Column("total", sa.Numeric(18, 2), nullable=False),  # amount + tax
        # USD per unit of the currency, and the date of that rate (NULL while not known: the
        # record is then left out of USD totals and listed as incomplete)
        sa.Column("fx_rate", sa.Numeric(18, 8)),
        sa.Column("fx_date", sa.Date()),
        sa.Column("total_usd", sa.Numeric(18, 2)),
    ]


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '15s'")
    op.execute("CREATE SEQUENCE cc_expense_ref")
    op.execute("CREATE SEQUENCE cc_expense_template_ref")

    op.create_table(
        "expense_templates",
        sa.Column(
            "id", UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()
        ),
        sa.Column(
            "ref",
            sa.Text(),
            nullable=False,
            unique=True,
            server_default=_ref("REC", "cc_expense_template_ref"),
        ),
        sa.Column("description", sa.Text(), nullable=False),
        _list("category_id"),
        sa.Column("beneficiary", sa.Text()),
        sa.Column("provider_id", UUID(as_uuid=True), sa.ForeignKey("providers.id")),
        _list("platform_id"),
        _list("entity_id"),
        _list("department_id"),
        sa.Column("currency", sa.String(3), nullable=False, server_default="USD"),
        sa.Column("amount", sa.Numeric(18, 2), nullable=False),
        sa.Column("tax", sa.Numeric(18, 2), nullable=False, server_default="0"),
        sa.Column("every", sa.Text(), nullable=False),  # month / quarter / year
        sa.Column("next_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date()),
        sa.Column("due_days", sa.SmallInteger(), nullable=False, server_default="0"),
        sa.Column("active", sa.Boolean(), nullable=False, server_default="true"),
        _who("created_by"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint("every IN ('month', 'quarter', 'year')", name="expense_templates_every"),
        sa.CheckConstraint("amount >= 0 AND tax >= 0", name="expense_templates_amounts"),
    )

    op.create_table(
        "expenses",
        sa.Column(
            "id", UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()
        ),
        sa.Column(
            "ref",
            sa.Text(),
            nullable=False,
            unique=True,
            server_default=_ref("EXP", "cc_expense_ref"),
        ),
        sa.Column("expense_date", sa.Date(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        _list("category_id"),
        sa.Column("beneficiary", sa.Text()),  # who is paid
        sa.Column("provider_id", UUID(as_uuid=True), sa.ForeignKey("providers.id")),
        sa.Column("requested_by", sa.Text()),  # who asked for it
        _list("platform_id"),
        _list("entity_id"),
        _list("department_id"),
        sa.Column("property_id", UUID(as_uuid=True), sa.ForeignKey("properties.id")),
        sa.Column("project", sa.Text()),
        *_money_columns(),
        sa.Column("due_date", sa.Date()),
        sa.Column("status", sa.Text(), nullable=False, server_default="draft"),
        sa.Column("status_reason", sa.Text()),  # why rejected or cancelled
        sa.Column("allocation_basis", sa.Text()),  # how a shared expense is split
        # where it came from: entered here, a provider fee, a renewal invoice, a recurring one
        sa.Column("source", sa.Text(), nullable=False, server_default="manual"),
        sa.Column("source_id", UUID(as_uuid=True)),
        sa.Column("template_id", UUID(as_uuid=True), sa.ForeignKey("expense_templates.id")),
        sa.Column("notes", sa.Text()),
        _who("created_by"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        _who("submitted_by"),
        sa.Column("submitted_at", sa.DateTime(timezone=True)),
        _who("approved_by"),
        sa.Column("approved_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "status IN (" + ", ".join(f"'{s}'" for s in STATES) + ")", name="expenses_status"
        ),
        sa.CheckConstraint(
            "source IN ('manual', 'fee', 'renewal', 'recurring')", name="expenses_source"
        ),
        sa.CheckConstraint(
            "amount >= 0 AND tax >= 0 AND total = amount + tax", name="expenses_total"
        ),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name="expenses_currency"),
        sa.CheckConstraint(
            "status NOT IN ('rejected', 'cancelled') OR btrim(coalesce(status_reason, '')) <> ''",
            name="expenses_reason",
        ),
        sa.CheckConstraint(
            "(fx_rate IS NULL) = (total_usd IS NULL)", name="expenses_usd_with_rate"
        ),
    )
    op.create_index("ix_expenses_date", "expenses", ["expense_date"])
    op.create_index("ix_expenses_status", "expenses", ["status"])
    op.create_index(
        "uq_expenses_source",
        "expenses",
        ["source", "source_id"],
        unique=True,
        postgresql_where=sa.text("source_id IS NOT NULL AND status <> 'cancelled'"),
    )

    op.create_table(
        "expense_payments",
        sa.Column(
            "id", UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()
        ),
        sa.Column(
            "expense_id",
            UUID(as_uuid=True),
            sa.ForeignKey("expenses.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("paid_on", sa.Date(), nullable=False),
        sa.Column("amount", sa.Numeric(18, 2), nullable=False),  # in the expense's currency
        _list("method_id"),
        sa.Column("account", sa.Text()),  # the account it was paid from
        sa.Column("transfer_ref", sa.Text()),
        sa.Column("note", sa.Text()),
        _who("created_by"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint("amount > 0", name="expense_payments_positive"),
    )
    op.create_index("ix_expense_payments_expense", "expense_payments", ["expense_id"])
    op.create_index("ix_expense_payments_paid_on", "expense_payments", ["paid_on"])

    op.create_table(
        "expense_allocations",
        sa.Column(
            "id", UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()
        ),
        sa.Column(
            "expense_id",
            UUID(as_uuid=True),
            sa.ForeignKey("expenses.id", ondelete="CASCADE"),
            nullable=False,
        ),
        _list("platform_id"),
        _list("entity_id"),
        sa.Column(
            "amount", sa.Numeric(18, 2), nullable=False
        ),  # this part, in the expense's currency
        sa.CheckConstraint("amount >= 0", name="expense_allocations_positive"),
        sa.CheckConstraint(
            "platform_id IS NOT NULL OR entity_id IS NOT NULL",
            name="expense_allocations_to_someone",
        ),
    )
    op.create_index("ix_expense_allocations_expense", "expense_allocations", ["expense_id"])


def downgrade() -> None:
    op.drop_table("expense_allocations")
    op.drop_table("expense_payments")
    op.drop_table("expenses")
    op.drop_table("expense_templates")
    op.execute("DROP SEQUENCE IF EXISTS cc_expense_ref")
    op.execute("DROP SEQUENCE IF EXISTS cc_expense_template_ref")
