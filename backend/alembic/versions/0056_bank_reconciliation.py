"""0056 — bank statement import and reconciliation (Control Center DF-07).

``bank_statement_imports`` is one imported statement file of a platform bank account (the
same file twice is refused by its SHA-256). ``bank_statement_lines`` keeps each line as the
bank wrote it, signed (+ in, - out), with its result. ``reconciliation_matches`` links a line
to a deposit claim or a withdrawal; an undone match stays, with who undid it and why. At most
one live match per line and per platform record. Nothing to backfill: it starts with the
first imported statement.
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0056"
down_revision = "0055"
branch_labels = None
depends_on = None

_UUID = postgresql.UUID(as_uuid=True)


def _id() -> sa.Column:
    return sa.Column("id", _UUID, primary_key=True, server_default=sa.text("gen_random_uuid()"))


def _user(name: str) -> sa.Column:
    return sa.Column(name, _UUID, sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)


def upgrade() -> None:
    op.create_table(
        "bank_statement_imports",
        _id(),
        sa.Column(
            "bank_account_id",
            _UUID,
            sa.ForeignKey("platform_bank_accounts.id"),
            nullable=False,
        ),
        sa.Column("file_name", sa.Text(), nullable=False),
        sa.Column("file_format", sa.Text(), nullable=False),
        sa.Column("file_sha256", sa.Text(), nullable=False, unique=True),
        sa.Column("line_count", sa.Integer(), nullable=False),
        sa.Column("period_from", sa.Date(), nullable=True),
        sa.Column("period_to", sa.Date(), nullable=True),
        sa.Column("columns", postgresql.JSONB(), nullable=False),
        sa.Column(
            "skipped_rows", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'")
        ),
        _user("imported_by"),
        sa.Column(
            "imported_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint("file_format IN ('csv', 'xlsx')", name="bank_statement_imports_format"),
    )

    op.create_table(
        "bank_statement_lines",
        _id(),
        sa.Column(
            "import_id",
            _UUID,
            sa.ForeignKey("bank_statement_imports.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "bank_account_id",
            _UUID,
            sa.ForeignKey("platform_bank_accounts.id"),
            nullable=False,
        ),
        sa.Column("row_no", sa.Integer(), nullable=False),
        sa.Column("booked_on", sa.Date(), nullable=False),
        sa.Column("amount", sa.Numeric(15, 2), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("reference", sa.Text(), nullable=True),
        sa.Column("counterparty", sa.Text(), nullable=True),
        sa.Column("balance_after", sa.Numeric(15, 2), nullable=True),
        sa.Column("raw", postgresql.JSONB(), nullable=False),
        sa.Column("fingerprint", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default="unmatched"),
        sa.Column(
            "duplicate_of",
            _UUID,
            sa.ForeignKey("bank_statement_lines.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "reversal_of",
            _UUID,
            sa.ForeignKey("bank_statement_lines.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("note", sa.Text(), nullable=True),
        _user("reviewed_by"),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint("amount <> 0", name="bank_statement_lines_amount"),
        sa.CheckConstraint(
            "status IN ('unmatched', 'matched', 'duplicate', 'reversed', 'excluded')",
            name="bank_statement_lines_status",
        ),
        sa.UniqueConstraint("import_id", "row_no", name="uq_bank_statement_lines_row"),
    )
    op.create_index(
        "ix_bank_statement_lines_fingerprint",
        "bank_statement_lines",
        ["bank_account_id", "fingerprint"],
    )
    op.create_index(
        "ix_bank_statement_lines_open",
        "bank_statement_lines",
        ["bank_account_id", "status"],
    )

    op.create_table(
        "reconciliation_matches",
        _id(),
        sa.Column(
            "line_id",
            _UUID,
            sa.ForeignKey("bank_statement_lines.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("target_type", sa.Text(), nullable=False),
        sa.Column("target_id", _UUID, nullable=False),
        sa.Column("amount", sa.Numeric(15, 2), nullable=False),
        sa.Column("method", sa.Text(), nullable=False),
        _user("matched_by"),
        sa.Column(
            "matched_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("undone_at", sa.DateTime(timezone=True), nullable=True),
        _user("undone_by"),
        sa.Column("undo_reason", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "target_type IN ('payment', 'withdrawal')", name="reconciliation_matches_target"
        ),
        sa.CheckConstraint(
            "method IN ('reference', 'amount_date', 'manual')", name="reconciliation_matches_method"
        ),
    )
    op.create_index(
        "uq_reconciliation_matches_live_line",
        "reconciliation_matches",
        ["line_id"],
        unique=True,
        postgresql_where=sa.text("undone_at IS NULL"),
    )
    op.create_index(
        "uq_reconciliation_matches_live_target",
        "reconciliation_matches",
        ["target_type", "target_id"],
        unique=True,
        postgresql_where=sa.text("undone_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_table("reconciliation_matches")
    op.drop_table("bank_statement_lines")
    op.drop_table("bank_statement_imports")
