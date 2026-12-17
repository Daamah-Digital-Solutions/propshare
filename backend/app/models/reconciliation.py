"""Bank statement reconciliation (Control Center DF-07) — DDL owned by alembic/0056.

Staff import a statement of one of the platform's bank accounts (CSV or Excel). Every line is
kept as the bank wrote it, then matched to what the platform recorded: a credit to a bank
transfer deposit claim, a debit to a manual bank withdrawal. Matching only records the link;
it never confirms a deposit or settles a withdrawal (those stay on their own desks).

A line ends in one of: ``unmatched``, ``matched``, ``duplicate`` (the same line came in an
earlier statement), ``reversed`` (paired with the line that cancelled it) or ``excluded``
(not a customer movement, e.g. a bank charge, with a note why).
"""

from __future__ import annotations

import datetime
import decimal
import uuid

from sqlalchemy import Date, DateTime, ForeignKey, Integer, Numeric, Text, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base

_NOW = func.now()

LINE_STATUSES = ("unmatched", "matched", "duplicate", "reversed", "excluded")
MATCH_TARGETS = ("payment", "withdrawal")
MATCH_METHODS = ("reference", "amount_date", "manual")


class BankStatementImport(Base):
    __tablename__ = "bank_statement_imports"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    bank_account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("platform_bank_accounts.id"), nullable=False
    )
    file_name: Mapped[str] = mapped_column(Text, nullable=False)
    file_format: Mapped[str] = mapped_column(Text, nullable=False)  # csv | xlsx
    file_sha256: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    line_count: Mapped[int] = mapped_column(Integer, nullable=False)
    period_from: Mapped[datetime.date | None] = mapped_column(Date)
    period_to: Mapped[datetime.date | None] = mapped_column(Date)
    columns: Mapped[object] = mapped_column(JSONB, nullable=False)  # field -> header used
    # dated rows with no amount (an opening balance, a total): listed, not imported
    skipped_rows: Mapped[object] = mapped_column(JSONB, nullable=False, server_default="[]")
    imported_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    imported_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=_NOW
    )


class BankStatementLine(Base):
    __tablename__ = "bank_statement_lines"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    import_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("bank_statement_imports.id", ondelete="CASCADE"),
        nullable=False,
    )
    bank_account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("platform_bank_accounts.id"), nullable=False
    )
    row_no: Mapped[int] = mapped_column(Integer, nullable=False)  # row in the file, 1-based
    booked_on: Mapped[datetime.date] = mapped_column(Date, nullable=False)
    amount: Mapped[decimal.Decimal] = mapped_column(Numeric(15, 2), nullable=False)  # + in, - out
    description: Mapped[str | None] = mapped_column(Text)
    reference: Mapped[str | None] = mapped_column(Text)
    counterparty: Mapped[str | None] = mapped_column(Text)
    balance_after: Mapped[decimal.Decimal | None] = mapped_column(Numeric(15, 2))
    raw: Mapped[object] = mapped_column(JSONB, nullable=False)  # the row's cells as written
    fingerprint: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="unmatched")
    duplicate_of: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("bank_statement_lines.id", ondelete="SET NULL")
    )
    reversal_of: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("bank_statement_lines.id", ondelete="SET NULL")
    )
    note: Mapped[str | None] = mapped_column(Text)
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    reviewed_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=_NOW
    )


class ReconciliationMatch(Base):
    """A statement line linked to a platform record. Undoing keeps the row (``undone_at``), so
    the history of who linked what, and who took it back, stays."""

    __tablename__ = "reconciliation_matches"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    line_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("bank_statement_lines.id", ondelete="CASCADE"),
        nullable=False,
    )
    target_type: Mapped[str] = mapped_column(Text, nullable=False)  # payment | withdrawal
    target_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    amount: Mapped[decimal.Decimal] = mapped_column(Numeric(15, 2), nullable=False)
    method: Mapped[str] = mapped_column(Text, nullable=False)  # reference | amount_date | manual
    matched_by: Mapped[uuid.UUID | None] = mapped_column(  # NULL = matched automatically
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    matched_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=_NOW
    )
    undone_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    undone_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    undo_reason: Mapped[str | None] = mapped_column(Text)
