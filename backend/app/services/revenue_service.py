"""The platform's revenue (Control Center DF-05), read from the ``platform_revenue_entries``
view (migration 0054): one line per fee event, positive for a fee earned, negative for a part
given away. Customer money never appears in it."""

from __future__ import annotations

import datetime as dt
import decimal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

EARNED: tuple[str, ...] = (
    "purchase_fee",
    "installment_fee",
    "secondary_market_fee",
    "liquidity_fee",
    "transfer_fee",
    "gift_fee",
    "family_transfer_fee",
    "withdrawal_fee",
    "management_fee",
    "other_fee",  # an older wallet fee whose source could not be told (0052)
)
GIVEN_AWAY: tuple[str, ...] = ("broker_commission", "lp_fee_share", "transfer_fee_refund")
# promotions the platform bore, shown apart: whether they come out of revenue is a business call
PROMOTIONS: tuple[str, ...] = ("pronova_discount", "crypto_shortfall", "reinvest_discount")


async def totals(
    session: AsyncSession,
    *,
    start: dt.datetime | None = None,
    end: dt.datetime | None = None,
) -> dict:
    """Revenue between ``start`` (included) and ``end`` (excluded), by kind, with the earned,
    given-away and promotion totals, and the net before and after promotions. (A line is unique
    by ``fee_kind`` + ``entry_key``.)"""
    rows = (
        await session.execute(
            text(
                "SELECT fee_kind, coalesce(sum(amount), 0) FROM platform_revenue_entries "
                "WHERE (CAST(:start AS timestamptz) IS NULL OR occurred_at >= :start) "
                "AND (CAST(:end AS timestamptz) IS NULL OR occurred_at < :end) "
                "GROUP BY fee_kind"
            ),
            {"start": start, "end": end},
        )
    ).all()
    by_kind = {kind: decimal.Decimal(amount) for kind, amount in rows}
    earned = sum((by_kind.get(k, decimal.Decimal(0)) for k in EARNED), decimal.Decimal(0))
    given = sum((by_kind.get(k, decimal.Decimal(0)) for k in GIVEN_AWAY), decimal.Decimal(0))
    promos = sum((by_kind.get(k, decimal.Decimal(0)) for k in PROMOTIONS), decimal.Decimal(0))
    return {
        "by_kind": by_kind,
        "earned": earned,
        "given_away": given,
        "promotions": promos,
        "net": earned + given,
        "net_after_promotions": earned + given + promos,
    }
