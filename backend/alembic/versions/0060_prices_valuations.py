"""0060 — when a unit price takes effect, and a property's valuation history (Control Center
DF-13).

* ``property_prices.effective_from``: when the price applies; every price so far applied when
  it was recorded, so it is backfilled from ``created_at`` (and defaults to now()).
* ``property_valuations``: one row per valuation (value, the date on the report, the valuer,
  the report document). The Listing Editor's valuation card stays the place a valuation is
  entered; each save that changes it adds a row (``app.models.listing_links``). Backfill:
  each listing's current valuation card is its first row. The report date is kept as written
  and read into a date only when it cannot be misread (2026-03-15, 15 March 2026, March 15,
  2026); the report document is linked when the listing has exactly one valuation document.
"""

from __future__ import annotations

import datetime as dt
import decimal
import re

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0060"
down_revision = "0059"
branch_labels = None
depends_on = None

PRICES_BACKFILL = "UPDATE property_prices SET effective_from = created_at"
_LIMIT = decimal.Decimal("1e16")  # numeric(18, 2)
_FORMATS = ("%Y-%m-%d", "%d %B %Y", "%d %b %Y", "%B %d, %Y", "%b %d, %Y", "%B %d %Y")


def report_date(text: str | None) -> dt.date | None:
    """A frozen copy of listing_service.valuation_date as of this migration."""
    value = re.sub(r"\s+", " ", str(text or "")).strip()
    for fmt in _FORMATS:
        try:
            return dt.datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    return None


def backfill(conn) -> int:
    rows = conn.execute(
        sa.text(
            "SELECT p.id, p.content -> 'valuation', p.updated_at, "
            "(SELECT CASE WHEN count(*) = 1 THEN min(d.id::text) END FROM documents d "
            " WHERE d.property_id = p.id AND d.type = 'valuation') "
            "FROM properties p WHERE p.content -> 'valuation' ->> 'value' IS NOT NULL"
        )
    ).all()
    added = 0
    for prop_id, card, updated_at, doc_id in rows:
        try:
            value = decimal.Decimal(str(card.get("value")))
            if not value.is_finite() or value <= 0 or value >= _LIMIT:
                continue
            value = value.quantize(decimal.Decimal("0.01"))
        except (decimal.InvalidOperation, ValueError):
            continue
        # when the card was last valued (the date the quarterly reminder reads), else the
        # listing's last change
        try:
            recorded = dt.date.fromisoformat(str(card.get("recordedOn") or ""))
            at = dt.datetime.combine(recorded, dt.time(), dt.UTC)
        except ValueError:
            at = updated_at
        written = (str(card.get("reportDate") or "").strip() or None) if card else None
        conn.execute(
            sa.text(
                "INSERT INTO property_valuations (property_id, value, valued_on, report_date_text,"
                " provider, document_id, source, created_at) VALUES (:p, :v, :d, :t, :pr, :doc,"
                " 'listing', :at)"
            ),
            {
                "p": prop_id,
                "v": value,
                "d": report_date(written),
                "t": written,
                "pr": (str(card.get("provider") or "").strip() or None),
                "doc": doc_id,
                "at": at,
            },
        )
        added += 1
    return added


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '15s'")
    op.add_column(
        "property_prices",
        sa.Column(
            "effective_from",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.execute(PRICES_BACKFILL)
    op.create_table(
        "property_valuations",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "property_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("properties.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("value", sa.Numeric(18, 2), nullable=False),
        sa.Column("valued_on", sa.Date(), nullable=True),
        sa.Column("report_date_text", sa.Text(), nullable=True),
        sa.Column("provider", sa.Text(), nullable=True),
        sa.Column(
            "document_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("documents.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column(
            "created_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint("value > 0", name="property_valuations_value"),
        sa.CheckConstraint(
            "source IN ('listing', 'listing_editor', 'content_edit')",
            name="property_valuations_source",
        ),
    )
    op.create_index(
        "ix_property_valuations_property", "property_valuations", ["property_id", "created_at"]
    )
    backfill(op.get_bind())


def downgrade() -> None:
    op.drop_index("ix_property_valuations_property", table_name="property_valuations")
    op.drop_table("property_valuations")
    op.drop_column("property_prices", "effective_from")
