"""The secondary market and the liquidity market (S-27 … S-31).

Secondary market (S-27 / S-28 / S-29): the offers by state, the trades in a period with
their sellers, buyers, units, value and fees, by property and by month, and the time from an
offer to its trade. A trade settles when it executes (wallets and units move in the same
transaction), so its settlement state is "settled at execution". A trade of an installment
plan position carries only the cash paid for it in ``gross``: its value is kept apart.

Liquidity market (S-30 / S-31), shown apart from the secondary market (REQ-068): the
providers, the exit requests (incoming, filled, open), the units, value and fees, and each
provider's file: what they hold, the requests they filled, with the seller and the price.
Committed liquidity is empty: the passive pool is locked off (``lp_passive_enabled``).

A trade or a fill is followed to the wallet entries and unit movements it made through
``source_type`` / ``source_id`` (DF-03 / DF-04). Amounts are USD (Q-06). The markets belong to
after-sales (with installments, certificates and transfers); a provider's file is a party's.
"""

from __future__ import annotations

import datetime as dt
import decimal
import uuid
from typing import Any

from sqlalchemy import and_, case, func, literal, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models import (
    Investment,
    OwnershipLedger,
    Property,
    SecondaryListing,
    Transaction,
    UserRole,
    Wallet,
)
from app.models.base import AppRole
from app.models.identity import User
from app.models.installments import InstallmentPlan
from app.models.liquidity import LpExitRequest, LpPosition
from app.models.secondary import SecondaryTrade
from app.services.control.access import PERSONAL, Staff
from app.services.control.dates import day_after
from app.services.control.export import check_size, csv_download
from app.services.control.investor_file import _iso, _money
from app.services.control.properties import _is_test
from app.services.control.sql import among

AREA = "after_sales"
PARTIES = "parties"
CURRENCY = "USD"
LIST_MAX = 500
_ZERO = decimal.Decimal(0)
LISTING_STATES = ("active", "sold", "cancelled")
REQUEST_STATES = ("open", "filled", "cancelled", "expired")
PERIOD_MAX_DAYS = 3660
COMMITTED_NOTE = (
    "Committed liquidity is empty: the passive liquidity pool is switched off on the platform, "
    "so no provider commits money ahead of a request."
)


# --------------------------------------------------------------------------- helpers
def _position_fee():
    """A position's liquidity fee. Positions from before 0045 hold 0 and kept the fee on their
    request only: then the request's fee, for the units this position took."""
    share = LpExitRequest.liquidity_fee * LpPosition.units / func.nullif(LpExitRequest.units, 0)
    return case(
        (
            and_(LpPosition.liquidity_fee == 0, LpExitRequest.liquidity_fee > 0),
            func.round(func.coalesce(share, 0), 2),
        ),
        else_=LpPosition.liquidity_fee,
    )


def _fee_of(p: LpPosition, r: LpExitRequest | None) -> decimal.Decimal:
    fee = decimal.Decimal(p.liquidity_fee or 0)
    if fee == 0 and r is not None and (r.liquidity_fee or 0) > 0 and r.units and p.units:
        return (decimal.Decimal(r.liquidity_fee) * p.units / r.units).quantize(
            decimal.Decimal("0.01"), rounding=decimal.ROUND_HALF_UP
        )
    return fee


def _pct(v: decimal.Decimal | None) -> str:
    """A rate as people read it: 3, 2.5 (never 3.000)."""
    return format(decimal.Decimal(v or 0).normalize(), "f")


def _period(start: dt.date | None, end: dt.date | None) -> tuple[dt.datetime, dt.datetime]:
    """[start, end] whole days in UTC; the last 30 days when not given."""
    today = dt.datetime.now(dt.UTC).date()
    end = end or today
    if start is None:
        if end < dt.date.min + dt.timedelta(days=29):
            raise AppError("CC_BAD_FILTER", "The period is not valid.", status_code=422)
        start = end - dt.timedelta(days=29)
    if start > end or (end - start).days > PERIOD_MAX_DAYS:
        raise AppError("CC_BAD_FILTER", "The period is not valid.", status_code=422)
    lo = dt.datetime.combine(start, dt.time.min, dt.UTC)
    hi = day_after(end)
    return lo, hi


def _pid(value: str | None) -> uuid.UUID | None:
    if not value:
        return None
    try:
        return uuid.UUID(value)
    except ValueError as exc:
        raise AppError("CC_BAD_FILTER", "No such property.", status_code=422) from exc


def _id(value: str, what: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError as exc:
        raise AppError("CC_NOT_FOUND", f"No such {what}.", status_code=404) from exc


def _person(staff: Staff, u: User | None) -> dict | None:
    if u is None:
        return None
    return {
        "id": str(u.id),
        "name": staff.show(u.full_name, PERSONAL),
        "email": staff.show(u.email, PERSONAL, "email"),
    }


async def _users(session: AsyncSession, ids: set) -> dict[uuid.UUID, User]:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    return {u.id: u for u in await session.scalars(select(User).where(among(User.id, ids)))}


async def _titles(session: AsyncSession, ids: set) -> dict[uuid.UUID, str]:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    return dict(
        (
            await session.execute(
                select(Property.id, Property.title).where(among(Property.id, ids))
            )
        ).all()
    )


def _hours(v: Any) -> str | None:
    """An interval in hours, two decimals."""
    if v is None:
        return None
    secs = v.total_seconds() if isinstance(v, dt.timedelta) else float(v)
    return str(decimal.Decimal(secs / 3600).quantize(decimal.Decimal("0.01")))


def _real(include_test: bool, people: tuple = (), prop_col: Any = None) -> list:
    """Test data (DF-02) left out unless asked for: a record of a test account (any of the
    people on it) or of a test listing."""
    if include_test:
        return []
    tests = select(User.id).where(User.is_test.is_(True))
    cond = [or_(c.is_(None), c.not_in(tests)) for c in people]
    if prop_col is not None:
        cond.append(or_(prop_col.is_(None), prop_col.not_in(select(Property.id).where(_is_test()))))
    return cond


def _lapsed():
    """Still open, past its time: the expiry job marks it on its next run; read as expired."""
    return and_(LpExitRequest.status == "open", LpExitRequest.expires_at <= func.now())


def _request_state():
    return case((_lapsed(), literal("expired")), else_=LpExitRequest.status)


def _test_text(include_test: bool) -> str:
    return "test data included" if include_test else "test data left out"


# --------------------------------------------------------------------------- S-27 secondary
def _trade_cond(
    lo: dt.datetime, hi: dt.datetime, prop: uuid.UUID | None, include_test: bool = False
):
    cond = [SecondaryTrade.created_at >= lo, SecondaryTrade.created_at < hi]
    if prop:
        cond.append(SecondaryTrade.property_id == prop)
    cond += _real(
        include_test,
        (SecondaryTrade.seller_id, SecondaryTrade.buyer_id),
        SecondaryTrade.property_id,
    )
    return and_(*cond)


async def secondary(
    session: AsyncSession,
    staff: Staff,
    *,
    start: dt.date | None = None,
    end: dt.date | None = None,
    property_id: str | None = None,
    include_test: bool = False,
) -> dict[str, Any]:
    staff.require(AREA)
    lo, hi = _period(start, end)
    prop = _pid(property_id)
    cond = _trade_cond(lo, hi, prop, include_test)
    offer_real = _real(include_test, (SecondaryListing.seller_id,), SecondaryListing.property_id)
    units_only = SecondaryTrade.plan_id.is_(None)
    figures = (
        await session.execute(
            select(
                func.count(SecondaryTrade.id),
                func.count(func.distinct(SecondaryTrade.seller_id)),
                func.count(func.distinct(SecondaryTrade.buyer_id)),
                func.coalesce(func.sum(SecondaryTrade.units), 0),
                func.coalesce(func.sum(SecondaryTrade.gross).filter(units_only), 0),
                func.count(SecondaryTrade.id).filter(~units_only),
                func.coalesce(func.sum(SecondaryTrade.gross).filter(~units_only), 0),
                func.coalesce(func.sum(SecondaryTrade.resale_fee), 0),
                func.coalesce(func.sum(SecondaryTrade.seller_fee), 0),
                func.coalesce(func.sum(SecondaryTrade.lp_fee_share), 0),
            ).where(cond)
        )
    ).one()
    (n, sellers, buyers, units, value, plan_n, plan_cash, buyer_fee, seller_fee, lp_share) = figures
    # from an offer to its trade: every trade against the offer it filled
    wait = await session.scalar(
        select(func.avg(SecondaryTrade.created_at - SecondaryListing.created_at))
        .join(SecondaryListing, SecondaryListing.id == SecondaryTrade.listing_id)
        .where(cond)
    )
    # the offers by state (made in the period; the open ones now, whenever made)
    lcond = [SecondaryListing.created_at >= lo, SecondaryListing.created_at < hi, *offer_real]
    if prop:
        lcond.append(SecondaryListing.property_id == prop)
    offers = dict(
        (
            await session.execute(
                select(SecondaryListing.status, func.count(SecondaryListing.id))
                .where(*lcond)
                .group_by(SecondaryListing.status)
            )
        ).all()
    )
    open_now = await session.scalar(
        select(func.count(SecondaryListing.id)).where(
            SecondaryListing.status == "active",
            *([SecondaryListing.property_id == prop] if prop else []),
            *offer_real,
        )
    )
    per_prop = (
        await session.execute(
            select(
                SecondaryTrade.property_id,
                func.count(SecondaryTrade.id),
                func.coalesce(func.sum(SecondaryTrade.units), 0),
                func.coalesce(func.sum(SecondaryTrade.gross).filter(units_only), 0),
                func.coalesce(func.sum(SecondaryTrade.resale_fee + SecondaryTrade.seller_fee), 0),
            )
            .where(cond)
            .group_by(SecondaryTrade.property_id)
            .order_by(func.count(SecondaryTrade.id).desc())
        )
    ).all()
    # bucket in UTC as 'YYYY-MM' (the database session runs in local time)
    month = func.to_char(func.timezone("UTC", SecondaryTrade.created_at), "YYYY-MM")
    per_month = (
        await session.execute(
            select(
                month,
                func.count(SecondaryTrade.id),
                func.coalesce(func.sum(SecondaryTrade.units), 0),
                func.coalesce(func.sum(SecondaryTrade.gross).filter(units_only), 0),
                func.coalesce(func.sum(SecondaryTrade.resale_fee + SecondaryTrade.seller_fee), 0),
            )
            .where(cond)
            .group_by(month)
            .order_by(month)
        )
    ).all()
    titles = await _titles(session, {p for p, *_ in per_prop})
    return {
        "currency": CURRENCY,
        "start": lo.date().isoformat(),
        "end": (hi - dt.timedelta(days=1)).date().isoformat(),
        "property_id": str(prop) if prop else None,
        "include_test": include_test,
        "trades": int(n or 0),
        "sellers": int(sellers or 0),
        "buyers": int(buyers or 0),
        "units": int(units or 0),
        "value": _money(value),
        "plan_trades": int(plan_n or 0),
        "plan_cash": _money(plan_cash),
        "buyer_fees": _money(buyer_fee),
        "seller_fees": _money(seller_fee),
        "provider_share": _money(lp_share),
        "avg_hours_to_trade": _hours(wait),
        "offers": {s: int(offers.get(s, 0)) for s in LISTING_STATES},
        "open_now": int(open_now or 0),
        "by_property": [
            {
                "property_id": str(p),
                "property": titles.get(p),
                "trades": int(c),
                "units": int(u),
                "value": _money(v),
                "fees": _money(f),
            }
            for p, c, u, v, f in per_prop
        ],
        "by_month": [
            {
                "month": m,
                "trades": int(c),
                "units": int(u),
                "value": _money(v),
                "fees": _money(f),
            }
            for m, c, u, v, f in per_month
        ],  # fmt: skip
    }


# --------------------------------------------------------------------------- S-28 offers
async def offers(
    session: AsyncSession, staff: Staff, *, state: str = "active", property_id: str | None = None,
    include_test: bool = False,
) -> dict[str, Any]:  # fmt: skip
    staff.require(AREA)
    if state not in (*LISTING_STATES, "all"):
        raise AppError("CC_BAD_FILTER", "Unknown offer state.", status_code=422)
    prop = _pid(property_id)
    real = _real(include_test, (SecondaryListing.seller_id,), SecondaryListing.property_id)
    cond = list(real)
    if state != "all":
        cond.append(SecondaryListing.status == state)
    if prop:
        cond.append(SecondaryListing.property_id == prop)
    counts = dict(
        (
            await session.execute(
                select(SecondaryListing.status, func.count(SecondaryListing.id))
                .where(*([SecondaryListing.property_id == prop] if prop else []), *real)
                .group_by(SecondaryListing.status)
            )
        ).all()
    )
    rows = list(
        await session.scalars(
            select(SecondaryListing)
            .where(*cond)
            .order_by(SecondaryListing.created_at.desc(), SecondaryListing.id)
            .limit(LIST_MAX)
        )
    )
    # a legacy offer names its purchase, not the property
    legacy = {x.investment_id for x in rows if x.property_id is None and x.investment_id}
    via: dict[uuid.UUID, uuid.UUID] = dict(
        (
            await session.execute(
                select(Investment.id, Investment.property_id).where(among(Investment.id, legacy))
            )
        ).all()
    ) if legacy else {}  # fmt: skip

    def prop_of(x: SecondaryListing) -> uuid.UUID | None:
        return x.property_id or via.get(x.investment_id)  # type: ignore[arg-type]

    users = await _users(session, {x.seller_id for x in rows})
    titles = await _titles(session, {prop_of(x) for x in rows})
    return {
        "state": state,
        "counts": {
            **{s: int(counts.get(s, 0)) for s in LISTING_STATES},
            "all": int(sum(counts.values())),
        },  # fmt: skip
        "rows": [
            {
                "id": str(x.id),
                "seller": _person(staff, users.get(x.seller_id)),
                "property_id": str(prop_of(x)) if prop_of(x) else None,
                "property": titles.get(prop_of(x)),  # type: ignore[arg-type]
                "plan": x.plan_id is not None,
                "units": x.units_for_sale,
                "remaining": x.units_remaining,
                "sold": x.units_for_sale - x.units_remaining,
                "price": _money(x.price_per_unit),
                "state": x.status,
                "at": _iso(x.created_at),
                "sold_at": _iso(x.sold_at),
                "cancelled_at": _iso(x.cancelled_at),
            }
            for x in rows
        ],
    }


# --------------------------------------------------------------------------- S-29 trades
def _trade_row(staff: Staff, t: SecondaryTrade, users: dict, titles: dict) -> dict[str, Any]:
    return {
        "id": str(t.id),
        "at": _iso(t.created_at),
        "property_id": str(t.property_id),
        "property": titles.get(t.property_id),
        "seller": _person(staff, users.get(t.seller_id)),
        "buyer": _person(staff, users.get(t.buyer_id)),
        "units": t.units,
        "price": _money(t.price_per_unit),
        "plan": t.plan_id is not None,
        # a plan position's trade: the cash paid for it, not the units' value
        "value": _money(t.gross),
        "buyer_fee": _money(t.resale_fee),
        "seller_fee": _money(t.seller_fee),
        "provider_units": t.lp_units,
        "provider_share": _money(t.lp_fee_share),
        "total_charged": _money(t.total_charged),
        "settlement": "settled_at_execution",
    }


async def trades(
    session: AsyncSession,
    staff: Staff,
    *,
    start: dt.date | None = None,
    end: dt.date | None = None,
    property_id: str | None = None,
    include_test: bool = False,
) -> dict[str, Any]:
    staff.require(AREA)
    lo, hi = _period(start, end)
    cond = _trade_cond(lo, hi, _pid(property_id), include_test)
    total = int(await session.scalar(select(func.count(SecondaryTrade.id)).where(cond)) or 0)
    rows = list(
        await session.scalars(
            select(SecondaryTrade)
            .where(cond)
            .order_by(SecondaryTrade.created_at.desc(), SecondaryTrade.id)
            .limit(LIST_MAX)
        )
    )
    users = await _users(session, {t.seller_id for t in rows} | {t.buyer_id for t in rows})
    titles = await _titles(session, {t.property_id for t in rows})
    return {"total": total, "rows": [_trade_row(staff, t, users, titles) for t in rows]}


async def _holding(
    session: AsyncSession, uid: uuid.UUID, prop: uuid.UUID, at: dt.datetime | None = None
) -> int:
    cond = [OwnershipLedger.user_id == uid, OwnershipLedger.property_id == prop]
    if at is not None:
        cond.append(OwnershipLedger.created_at <= at)
    return int(
        await session.scalar(select(func.coalesce(func.sum(OwnershipLedger.units), 0)).where(*cond))
        or 0
    )


async def _entries(session: AsyncSession, staff: Staff, source_type: str, sid: uuid.UUID):
    """The wallet entries and unit movements one event made (DF-03 / DF-04)."""
    txs = list(
        await session.scalars(
            select(Transaction)
            .where(Transaction.source_type == source_type, Transaction.source_id == sid)
            .order_by(Transaction.created_at, Transaction.id)
        )
    )
    moves = list(
        await session.scalars(
            select(OwnershipLedger)
            .where(OwnershipLedger.source_type == source_type, OwnershipLedger.source_id == sid)
            .order_by(OwnershipLedger.created_at, OwnershipLedger.id)
        )
    )
    users = await _users(session, {t.user_id for t in txs} | {m.user_id for m in moves})
    return (
        [
            {
                "id": str(t.id),
                "who": _person(staff, users.get(t.user_id)),
                "type": getattr(t.type, "value", str(t.type)),
                "amount": _money(t.amount),
                "status": t.status,
                "at": _iso(t.created_at),
            }
            for t in txs
        ],
        [
            {
                "id": str(m.id),
                "who": _person(staff, users.get(m.user_id)),
                "units": m.units,
                "reason": m.reason,
                "at": _iso(m.created_at),
            }
            for m in moves
        ],
    )


async def trade(session: AsyncSession, staff: Staff, trade_id: str) -> dict[str, Any]:
    staff.require(AREA)
    t = await session.get(SecondaryTrade, _id(trade_id, "trade"))
    if t is None:
        raise AppError("CC_NOT_FOUND", "No such trade.", status_code=404)
    listing = await session.get(SecondaryListing, t.listing_id)
    users = await _users(session, {t.seller_id, t.buyer_id})
    titles = await _titles(session, {t.property_id})
    wallet, units = await _entries(session, staff, "secondary_trade", t.id)
    plan = None
    if t.plan_id:
        # the trade names the plan the BUYER got, the offer names the seller's: the same plan
        # when the whole plan passed, a new plan split from it for a part (0042)
        p = await session.get(InstallmentPlan, t.plan_id)
        seller_plan = listing.plan_id if listing is not None else None
        part = seller_plan is not None and seller_plan != t.plan_id
        holder = (await _users(session, {p.investor_id})).get(p.investor_id) if p else None
        plan = {
            "id": str(t.plan_id),
            "whole": not part,
            "holder_now": _person(staff, holder),
            "buyer_plan_id": str(t.plan_id),
            "seller_plan_id": str(seller_plan) if part else None,
            "position_value": _money(t.position_value),
            "paid_principal": _money(t.paid_principal),
            "assumed_principal": _money(t.assumed_principal),
            "assumed_fees": _money(t.assumed_fees),
        }
    return {
        **_trade_row(staff, t, users, titles),
        "offer": None
        if listing is None
        else {
            "id": str(listing.id),
            "units": listing.units_for_sale,
            "remaining": listing.units_remaining,
            "state": listing.status,
            "at": _iso(listing.created_at),
        },
        "hours_to_trade": _hours(t.created_at - listing.created_at) if listing else None,
        # what the seller held right after the trade (its ledger rows share its time) and now
        "seller_held_after": await _holding(session, t.seller_id, t.property_id, t.created_at),
        "seller_holds_now": await _holding(session, t.seller_id, t.property_id),
        "plan_position": plan,
        "wallet_entries": wallet,
        "unit_movements": units,
    }


async def trades_csv(
    session: AsyncSession,
    staff: Staff,
    *,
    start: dt.date | None = None,
    end: dt.date | None = None,
    property_id: str | None = None,
    include_test: bool = False,
    ip: str | None = None,
) -> tuple[bytes, str]:
    """R-13: the trades of a period, as listed."""
    staff.require_export(AREA)
    lo, hi = _period(start, end)
    cond = _trade_cond(lo, hi, _pid(property_id), include_test)
    total = int(await session.scalar(select(func.count(SecondaryTrade.id)).where(cond)) or 0)
    check_size(total)
    rows = list(
        await session.scalars(
            select(SecondaryTrade).where(cond).order_by(SecondaryTrade.created_at)
        )
    )
    users = await _users(session, {t.seller_id for t in rows} | {t.buyer_id for t in rows})
    titles = await _titles(session, {t.property_id for t in rows})

    def who(p: dict | None) -> str:
        return " · ".join(x for x in ((p or {}).get("name"), (p or {}).get("email")) if x)

    offers = {
        x.id: x
        for x in await session.scalars(
            select(SecondaryListing).where(among(SecondaryListing.id, {t.listing_id for t in rows}))
        )
    } if rows else {}  # fmt: skip

    def offer_of(t: SecondaryTrade) -> tuple[Any, Any]:
        x = offers.get(t.listing_id)
        return (x.units_for_sale, _hours(t.created_at - x.created_at)) if x else ("", "")

    data = [(_trade_row(staff, t, users, titles), *offer_of(t)) for t in rows]
    return await csv_download(
        session,
        staff,
        list_key="secondary_trades",
        title="Secondary market trades (USD)",
        entity_type="secondary_trade",
        filters_text=f"from {lo.date()} to {(hi - dt.timedelta(days=1)).date()}"
        + (f", property={property_id}" if property_id else "")
        + f", {_test_text(include_test)}",
        header=["Trade id", "Date (UTC)", "Property", "Seller", "Buyer", "Units offered",
                "Units sold", "Hours from offer to trade", "Price per unit",
                "Installment position", "Value (cash paid for a plan position)", "Buyer fee",
                "Seller fee", "Units from providers", "Provider share", "Charged to buyer",
                "Settlement"],
        rows=[[r["id"], r["at"], r["property"] or r["property_id"], who(r["seller"]),
               who(r["buyer"]), offered, r["units"], hours or "", r["price"],
               "yes" if r["plan"] else "no", r["value"], r["buyer_fee"], r["seller_fee"],
               r["provider_units"], r["provider_share"], r["total_charged"],
               "Settled at execution"] for r, offered, hours in data],
        ip=ip,
    )  # fmt: skip


# --------------------------------------------------------------------------- S-31 liquidity
def _providers():
    """Everyone who is a liquidity provider: the role, or a position held."""
    return or_(
        User.id.in_(select(UserRole.user_id).where(UserRole.role == AppRole.liquidity_provider)),
        User.id.in_(select(LpPosition.lp_user_id)),
    )


async def liquidity(
    session: AsyncSession, staff: Staff, *, start: dt.date | None = None,
    end: dt.date | None = None, include_test: bool = False,
) -> dict[str, Any]:  # fmt: skip
    staff.require(AREA)
    lo, hi = _period(start, end)
    rreal = _real(include_test, (LpExitRequest.seller_id,), LpExitRequest.property_id)
    preal = _real(
        include_test, (LpPosition.lp_user_id, LpExitRequest.seller_id), LpPosition.property_id
    )
    made = and_(LpExitRequest.created_at >= lo, LpExitRequest.created_at < hi, *rreal)
    filled = and_(LpExitRequest.filled_at >= lo, LpExitRequest.filled_at < hi, *rreal)
    incoming = int(await session.scalar(select(func.count(LpExitRequest.id)).where(made)) or 0)
    n_filled = int(
        await session.scalar(
            select(func.count(LpExitRequest.id)).where(filled, LpExitRequest.status == "filled")
        )
        or 0
    )
    # what providers really bought in the period: their fills, partial ones included (a
    # request partly filled and then cancelled or expired never reaches "filled")
    fee = _position_fee()
    fills, f_units, f_paid, f_fee, f_net = (
        await session.execute(
            select(
                func.count(LpPosition.id),
                func.coalesce(func.sum(LpPosition.units), 0),
                func.coalesce(func.sum(LpPosition.principal_amount), 0),
                func.coalesce(func.sum(fee), 0),
                func.coalesce(func.sum(LpPosition.principal_amount - fee), 0),
            )
            .select_from(LpPosition)
            .outerjoin(LpExitRequest, LpExitRequest.id == LpPosition.exit_request_id)
            .where(
                LpPosition.classification == "active",
                LpPosition.created_at >= lo,
                LpPosition.created_at < hi,
                *preal,
            )
        )
    ).one()
    # open and not lapsed: the Open tab's own rule (a lapsed one reads as expired)
    open_now = int(
        await session.scalar(
            select(func.count(LpExitRequest.id)).where(_request_state() == "open", *rreal)
        )
        or 0
    )
    st = _request_state()
    by_state = dict(
        (
            await session.execute(select(st, func.count(LpExitRequest.id)).where(made).group_by(st))
        ).all()
    )
    active_providers = int(
        await session.scalar(
            select(func.count(func.distinct(LpPosition.lp_user_id)))
            .select_from(LpPosition)
            .outerjoin(LpExitRequest, LpExitRequest.id == LpPosition.exit_request_id)
            .where(
                LpPosition.classification == "active",
                LpPosition.created_at >= lo,
                LpPosition.created_at < hi,
                *preal,
            )
        )
        or 0
    )
    providers = int(
        await session.scalar(
            select(func.count(User.id)).where(_providers(), *_real(include_test, (User.id,)))
        )
        or 0
    )
    wait = await session.scalar(
        select(func.avg(LpExitRequest.filled_at - LpExitRequest.created_at)).where(
            filled, LpExitRequest.status == "filled"
        )
    )
    return {
        "currency": CURRENCY,
        "start": lo.date().isoformat(),
        "end": (hi - dt.timedelta(days=1)).date().isoformat(),
        "include_test": include_test,
        "providers": providers,
        "active_providers": active_providers,
        "incoming": incoming,
        "filled": n_filled,
        "fills": int(fills or 0),
        "open_now": open_now,
        "incoming_by_state": {s: int(by_state.get(s, 0)) for s in REQUEST_STATES},
        "units": int(f_units or 0),
        "value": _money(f_paid),
        "fees": _money(f_fee),
        "paid_to_sellers": _money(f_net),
        "avg_hours_to_fill": _hours(wait),
    }


async def requests(
    session: AsyncSession, staff: Staff, *, state: str = "open", limit: int | None = LIST_MAX,
    include_test: bool = False,
) -> dict[str, Any]:  # fmt: skip
    staff.require(AREA)
    if state not in (*REQUEST_STATES, "all"):
        raise AppError("CC_BAD_FILTER", "Unknown request state.", status_code=422)
    real = _real(include_test, (LpExitRequest.seller_id,), LpExitRequest.property_id)
    st = _request_state()  # a lapsed open request reads as expired, in counts and rows
    cond = list(real) if state == "all" else [st == state, *real]
    counts = dict(
        (
            await session.execute(
                select(st, func.count(LpExitRequest.id)).where(*real).group_by(st)
            )
        ).all()
    )
    q = (
        select(LpExitRequest, st.label("derived"))
        .where(*cond)
        .order_by(LpExitRequest.created_at.desc(), LpExitRequest.id)
    )
    got = (await session.execute(q.limit(limit) if limit else q)).all()
    rows = [r for r, _ in got]
    # the state as the database read it, the same clock as the counts and the filter
    derived = {r.id: str(s) for r, s in got}
    # a request can be filled in parts, by more than one provider
    fillers: dict[uuid.UUID, list[uuid.UUID]] = {}
    if rows:
        for rid, uid in await session.execute(
            select(LpPosition.exit_request_id, LpPosition.lp_user_id)
            .where(among(LpPosition.exit_request_id, [r.id for r in rows]))
            .order_by(LpPosition.created_at)
        ):
            if uid not in fillers.setdefault(rid, []):
                fillers[rid].append(uid)
    every = {u for us in fillers.values() for u in us}
    users = await _users(session, {r.seller_id for r in rows} | every)
    titles = await _titles(session, {r.property_id for r in rows})
    return {
        "state": state,
        "counts": {
            **{s: int(counts.get(s, 0)) for s in REQUEST_STATES},
            "all": int(sum(counts.values())),
        },  # fmt: skip
        "rows": [
            {
                "id": str(r.id),
                "seller": _person(staff, users.get(r.seller_id)),
                "providers": [_person(staff, users.get(u)) for u in fillers.get(r.id, [])],
                "property_id": str(r.property_id),
                "property": titles.get(r.property_id),
                "plan": r.plan_id is not None,
                "units": r.units,
                "unit_price": _money(r.unit_price_snapshot),
                "discount_pct": _pct(r.discount_pct_snapshot),
                "gross": _money(r.gross),
                "fee": _money(r.liquidity_fee),
                "seller_net": _money(r.seller_net),
                "state": derived[r.id],
                "at": _iso(r.created_at),
                "expires_at": _iso(r.expires_at),
                "filled_at": _iso(r.filled_at),
            }
            for r in rows
        ],
    }


async def request(session: AsyncSession, staff: Staff, request_id: str) -> dict[str, Any]:
    """One exit request to the providers: who asked, each fill of it (a request can be filled in
    parts, by more than one provider) and the wallet entries and unit movements each fill made."""
    staff.require(AREA)
    rid = _id(request_id, "request")
    got = (
        await session.execute(
            select(LpExitRequest, _request_state().label("derived")).where(LpExitRequest.id == rid)
        )
    ).first()
    if got is None:
        raise AppError("CC_NOT_FOUND", "No such request.", status_code=404)
    r, state = got
    positions = list(
        await session.scalars(
            select(LpPosition)
            .where(LpPosition.exit_request_id == r.id)
            .order_by(LpPosition.created_at, LpPosition.id)
        )
    )
    users = await _users(session, {r.seller_id} | {x.lp_user_id for x in positions})
    titles = await _titles(session, {r.property_id})
    fills = []
    for x in positions:
        wallet, units = await _entries(session, staff, "lp_position", x.id)
        fills.append(
            {
                "id": str(x.id),
                "provider": _person(staff, users.get(x.lp_user_id)),
                "units": x.units,
                "paid": _money(x.principal_amount),
                "fee": _money(_fee_of(x, r)),
                "state": x.status,
                "at": _iso(x.created_at),
                "wallet_entries": wallet,
                "unit_movements": units,
            }
        )
    return {
        "id": str(r.id),
        "seller": _person(staff, users.get(r.seller_id)),
        "property_id": str(r.property_id),
        "property": titles.get(r.property_id),
        "plan": r.plan_id is not None,
        "units": r.units,
        "units_remaining": r.units_remaining,
        "unit_price": _money(r.unit_price_snapshot),
        "discount_pct": _pct(r.discount_pct_snapshot),
        "gross": _money(r.gross),
        "fee": _money(r.liquidity_fee),
        "seller_net": _money(r.seller_net),
        "state": str(state),
        "at": _iso(r.created_at),
        "expires_at": _iso(r.expires_at),
        "filled_at": _iso(r.filled_at),
        "cancelled_at": _iso(r.cancelled_at),
        "hours_to_fill": _hours(r.filled_at - r.created_at) if r.filled_at else None,
        "fills": fills,
    }


async def requests_csv(
    session: AsyncSession, staff: Staff, *, state: str = "all", include_test: bool = False,
    ip: str | None = None,
) -> tuple[bytes, str]:  # fmt: skip
    """R-15: the exit requests of the liquidity market, as listed (the newest first)."""
    staff.require_export(AREA)
    head = await requests(session, staff, state=state, limit=1, include_test=include_test)
    check_size(head["counts"][state])
    data = await requests(session, staff, state=state, limit=None, include_test=include_test)

    def who(p: dict | None) -> str:
        return " · ".join(x for x in ((p or {}).get("name"), (p or {}).get("email")) if x)

    return await csv_download(
        session,
        staff,
        list_key="liquidity_requests",
        title="Liquidity market: exit requests (USD)",
        entity_type="lp_exit_request",
        filters_text=f"state={state}, {_test_text(include_test)}; an open request past its"
        " time reads as expired",
        header=["Request id", "Made (UTC)", "Property", "Seller", "Provider", "Units",
                "Unit price", "Discount %", "Value", "Liquidity fee", "Paid to seller",
                "Installment position", "State", "Filled (UTC)", "Expires (UTC)"],
        rows=[[r["id"], r["at"], r["property"] or r["property_id"], who(r["seller"]),
               "; ".join(who(p) for p in r["providers"]), r["units"], r["unit_price"],
               r["discount_pct"], r["gross"], r["fee"], r["seller_net"],
               "yes" if r["plan"] else "no", r["state"],
               r["filled_at"] or "", r["expires_at"] or ""] for r in data["rows"]],
        ip=ip,
    )  # fmt: skip


# --------------------------------------------------------------------------- S-30 providers
async def providers(
    session: AsyncSession, staff: Staff, *, include_test: bool = False
) -> dict[str, Any]:
    staff.require(PARTIES)
    who = and_(_providers(), *_real(include_test, (User.id,)))
    total = int(await session.scalar(select(func.count(User.id)).where(who)) or 0)
    users = list(
        await session.scalars(
            select(User).where(who).order_by(User.created_at.desc()).limit(LIST_MAX)
        )
    )
    ids = [u.id for u in users]
    pos: dict[uuid.UUID, tuple[int, int, decimal.Decimal]] = {}
    if ids:
        for uid, n, active, principal in await session.execute(
            select(
                LpPosition.lp_user_id,
                func.count(LpPosition.id),
                func.count(LpPosition.id).filter(LpPosition.status == "active"),
                func.coalesce(
                    func.sum(LpPosition.principal_amount).filter(
                        LpPosition.classification == "active"
                    ),
                    0,
                ),
            )
            .where(among(LpPosition.lp_user_id, ids))
            .group_by(LpPosition.lp_user_id)
        ):
            pos[uid] = (int(n), int(active), principal)
    balances = dict(
        (
            await session.execute(
                select(Wallet.user_id, Wallet.balance).where(among(Wallet.user_id, ids))
            )
        ).all()
    ) if ids else {}  # fmt: skip
    role = set(
        await session.scalars(
            select(UserRole.user_id).where(
                UserRole.role == AppRole.liquidity_provider, among(UserRole.user_id, ids)
            )
        )
    ) if ids else set()  # fmt: skip
    return {
        "currency": CURRENCY,
        "total": total,
        "include_test": include_test,
        "rows": [
            {
                **_person(staff, u),  # type: ignore[dict-item]
                "role": u.id in role,
                "account": "closed" if u.closed_at else "active",
                "test": bool(u.is_test),
                "positions": pos.get(u.id, (0, 0, _ZERO))[0],
                "active_positions": pos.get(u.id, (0, 0, _ZERO))[1],
                "bought": _money(pos.get(u.id, (0, 0, _ZERO))[2]),
                "available": _money(balances.get(u.id)),
                "joined_at": _iso(u.created_at),
            }
            for u in users
        ],
    }


async def _provider(session: AsyncSession, staff: Staff, provider_id: str) -> User:
    staff.require(PARTIES)
    uid = _id(provider_id, "provider")
    u = await session.scalar(select(User).where(User.id == uid, _providers()))
    if u is None:
        raise AppError("CC_NOT_FOUND", "No such provider.", status_code=404)
    return u


async def provider(
    session: AsyncSession, staff: Staff, provider_id: str, *, limit: int | None = LIST_MAX
) -> dict[str, Any]:
    u = await _provider(session, staff, provider_id)
    q = (
        select(LpPosition)
        .where(LpPosition.lp_user_id == u.id)
        .order_by(LpPosition.created_at.desc(), LpPosition.id)
    )
    rows = list(await session.scalars(q.limit(limit) if limit else q))
    total = int(
        await session.scalar(select(func.count(LpPosition.id)).where(LpPosition.lp_user_id == u.id))
        or 0
    )
    reqs = {
        r.id: r
        for r in await session.scalars(
            select(LpExitRequest).where(
                among(LpExitRequest.id, [p.exit_request_id for p in rows if p.exit_request_id])
            )
        )
    } if rows else {}  # fmt: skip
    sellers = await _users(session, {r.seller_id for r in reqs.values()})
    titles = await _titles(session, {p.property_id for p in rows})
    # what they still hold of each property they bought into, from the unit ledger
    held = dict(
        (
            await session.execute(
                select(OwnershipLedger.property_id, func.sum(OwnershipLedger.units))
                .where(OwnershipLedger.user_id == u.id)
                .group_by(OwnershipLedger.property_id)
                .having(func.sum(OwnershipLedger.units) != 0)
            )
        ).all()
    )
    held_titles = await _titles(session, set(held))
    balance = await session.scalar(select(Wallet.balance).where(Wallet.user_id == u.id))
    has_role = await session.scalar(
        select(UserRole.id).where(
            UserRole.user_id == u.id, UserRole.role == AppRole.liquidity_provider
        )
    )
    bought, fees = (
        await session.execute(
            select(
                func.coalesce(func.sum(LpPosition.principal_amount), 0),
                func.coalesce(func.sum(_position_fee()), 0),
            )
            .select_from(LpPosition)
            .outerjoin(LpExitRequest, LpExitRequest.id == LpPosition.exit_request_id)
            .where(LpPosition.lp_user_id == u.id, LpPosition.classification == "active")
        )
    ).one()
    # 5 (REQ-066): what the provider sold on, on the secondary market
    sold_total = int(
        await session.scalar(
            select(func.count(SecondaryTrade.id)).where(SecondaryTrade.seller_id == u.id)
        )
        or 0
    )
    sq = (
        select(SecondaryTrade)
        .where(SecondaryTrade.seller_id == u.id)
        .order_by(SecondaryTrade.created_at.desc(), SecondaryTrade.id)
    )
    sold = list(await session.scalars(sq.limit(limit) if limit else sq))
    s_units, s_value, s_share = (
        await session.execute(
            select(
                func.coalesce(func.sum(SecondaryTrade.units), 0),
                func.coalesce(func.sum(SecondaryTrade.gross), 0),
                func.coalesce(func.sum(SecondaryTrade.lp_fee_share), 0),
            ).where(SecondaryTrade.seller_id == u.id)
        )
    ).one()
    buyers = await _users(session, {t.buyer_id for t in sold})
    titles |= await _titles(session, {t.property_id for t in sold})
    return {
        **_person(staff, u),  # type: ignore[dict-item]
        "phone": staff.show(u.phone, PERSONAL, "phone"),
        "role": bool(has_role),
        "account": "closed" if u.closed_at else "active",
        "test": bool(u.is_test),
        "joined_at": _iso(u.created_at),
        "currency": CURRENCY,
        "liquidity": {
            # what the platform manages: the wallet; nothing is committed ahead (passive off)
            "available": _money(balance),
            "committed": None,
            "committed_note": COMMITTED_NOTE,
            "bought": _money(bought),
            "fees": _money(fees),
            "sold_units": int(s_units or 0),
            "sold_value": _money(s_value),
            "fee_share": _money(s_share),
        },
        "holdings": [
            {"property_id": str(p), "property": held_titles.get(p), "units": int(n)}
            for p, n in sorted(held.items(), key=lambda x: held_titles.get(x[0]) or "")
        ],
        "positions_total": total,
        "positions": [
            {
                "id": str(p.id),
                "classification": p.classification,
                "property_id": str(p.property_id) if p.property_id else None,
                "property": titles.get(p.property_id),  # type: ignore[arg-type]
                "units": p.units,
                "unit_price": _money(p.unit_price_snapshot) if p.unit_price_snapshot else None,
                "discount_pct": _pct(p.discount_pct) if p.discount_pct is not None else None,
                "paid": _money(p.principal_amount),
                "fee": _money(_fee_of(p, reqs.get(p.exit_request_id))),  # type: ignore[arg-type]
                "plan": p.plan_id is not None,
                "seller": _person(
                    staff,
                    sellers.get(reqs[p.exit_request_id].seller_id)
                    if p.exit_request_id in reqs
                    else None,
                ),
                "request_id": str(p.exit_request_id) if p.exit_request_id else None,
                "state": p.status,
                "settled_at": _iso(p.created_at),
            }
            for p in rows
        ],
        "sales_total": sold_total,
        "sales": [
            {
                "id": str(t.id),
                "at": _iso(t.created_at),
                "property_id": str(t.property_id),
                "property": titles.get(t.property_id),
                "buyer": _person(staff, buyers.get(t.buyer_id)),
                "units": t.units,
                "provider_units": t.lp_units,
                "price": _money(t.price_per_unit),
                "plan": t.plan_id is not None,
                "value": _money(t.gross),
                "fee_share": _money(t.lp_fee_share),
            }
            for t in sold
        ],
    }


async def provider_csv(
    session: AsyncSession, staff: Staff, provider_id: str, *, ip: str | None = None
) -> tuple[bytes, str]:
    """R-14 (the dealings part): the requests filled, with the seller, the price, the value and
    the fee; the account statement itself is the wallet statement in the person's file."""
    staff.require_export_any(PARTIES, "finance")
    head = await provider(session, staff, provider_id, limit=1)
    check_size(head["positions_total"] + head["sales_total"])
    f = await provider(session, staff, provider_id, limit=None)

    def who(p: dict | None) -> str:
        return " · ".join(x for x in ((p or {}).get("name"), (p or {}).get("email")) if x)

    return await csv_download(
        session,
        staff,
        list_key="provider_positions",
        title=f"Liquidity provider dealings of {who(f) or f['id']} ({f['id']}), USD",
        entity_type="user",
        entity_id=f["id"],
        filters_text=f"provider={f['id']}",
        header=["Section", "Record id", "Request id", "Date (UTC)", "Property",
                "Seller / buyer", "Units", "Unit price", "Discount %", "Paid / value",
                "Liquidity fee / provider's fee share", "Installment position", "State"],
        rows=[["Bought (request filled)", p["id"], p["request_id"] or "", p["settled_at"],
               p["property"] or "", who(p["seller"]), p["units"] or "", p["unit_price"] or "",
               p["discount_pct"] or "", p["paid"], p["fee"], "yes" if p["plan"] else "no",
               p["state"]] for p in f["positions"]]
        + [["Sold (secondary market)", t["id"], "", t["at"], t["property"] or "",
            who(t["buyer"]), t["units"], t["price"], "", t["value"], t["fee_share"],
            "yes" if t["plan"] else "no", "settled"] for t in f["sales"]],
        ip=ip,
    )  # fmt: skip
