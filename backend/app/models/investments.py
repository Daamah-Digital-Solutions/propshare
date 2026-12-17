"""Investment-engine models (Phase 5) — DDL owned by alembic/0006.

``platform_settings`` is the admin-configurable key/value store the fee logic
READS (never hardcoded constants): ``platform_fee_pct`` (charged at purchase) and
``management_fee_pct`` (annual, charged in Phase 6).

``ownership_ledger`` is the append-only record of unit movements — one row per
purchase (and, later, per transfer/sale). It is the source of truth for unit
ownership; ``properties.available_units`` is the fast running counter guarded by
``SELECT ... FOR UPDATE`` + a DB CHECK.
"""

from __future__ import annotations

import datetime
import decimal
import uuid

from sqlalchemy import DateTime, ForeignKey, Integer, Numeric, Text, event, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.sources import UNIT_SOURCES
from app.models.base import Base

_NOW = func.now()


class PlatformSetting(Base):
    __tablename__ = "platform_settings"

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=_NOW
    )


class OwnershipLedger(Base):
    __tablename__ = "ownership_ledger"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    property_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("properties.id", ondelete="CASCADE"), nullable=False
    )
    investment_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("investments.id", ondelete="SET NULL")
    )
    units: Mapped[int] = mapped_column(Integer, nullable=False)  # +acquired / -released
    unit_price: Mapped[decimal.Decimal] = mapped_column(Numeric(15, 2), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)  # purchase | ...
    # Phase 9 (Decision 2) — the management-fee rate the owner CONSENTED TO, stamped at
    # acquisition. Original investors carry their snapshot rate; LP/secondary-acquired
    # units carry the platform rate at acquisition. Phase-6 derives the rental fee base
    # from this per-row rate (never a global re-derive). NULL on release/legacy rows.
    fee_rate: Mapped[decimal.Decimal | None] = mapped_column(Numeric(6, 3))
    # The transfer this movement belongs to (0035): a ``family_transfers`` or an
    # ``estate_transfers`` row, so a movement can name the other person. NULL otherwise.
    ref_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    # 0053 — the one event that moved these units (Control Center DF-04): a key of
    # app.core.sources.UNIT_SOURCES and that row's id. A reinvestment names its own row.
    # NULL on older rows the backfill could not tell; a new row must give it (see below).
    source_type: Mapped[str | None] = mapped_column(Text)
    source_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=_NOW
    )


@event.listens_for(OwnershipLedger, "before_insert")
def _unit_movement_names_its_source(_mapper, _connection, row: OwnershipLedger) -> None:
    # a programming error, never a user one: every unit movement must say what it is
    known = row.source_type in UNIT_SOURCES and row.source_id is not None
    # a row that names itself (a reinvestment) must carry the very id it names
    if row.source_type == "ownership_ledger" and row.source_id != row.id:
        known = False
    if not known:
        raise ValueError(
            f"unit movement without a known source: {row.source_type!r} {row.source_id!r}"
        )
