"""S-19: a property's file in the Control Center (P3-5). One function per tab, all read only.

* overview      the listing's data (place, project, developer, owner, SPV, the two states, the
                approved value and its currency), its documents and valuations, and its
                dealings: units offered, sold and still for sale, buyers and current holders
* buyers        who bought it: each purchase and each installment plan started on it (the
                property cards' own rule, ``property_service.attach_live_investors``), so the
                count here is the card's count; each row opens the investor's file
* overdue       installments of running plans on it that are late (``overdue_payments``' rule)
* transfers     units of it sent from one person to another
* secondary     resale listings and the trades made on them
* liquidity     requests to sell to a liquidity provider and the positions providers hold
* prices        the unit price with the date each took effect, the valuations, and the prices
                paid on the secondary market
* returns       the distributions: collected, paid out, the management fee and what is left,
                the period and how many were paid

People are shown by ``Staff.show``: a role that does not see personal data gets them masked.
Documents are listed by their details only; opening one stays in the listing editor.
"""

from __future__ import annotations

import datetime as dt
import decimal
import uuid
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models import Document, Investment, Property, SecondaryListing
from app.models.base import InvestmentStatus
from app.models.developers import Project, SavedDeveloper
from app.models.distributions import Distribution, DistributionItem
from app.models.identity import User
from app.models.installments import InstallmentPayment, InstallmentPlan
from app.models.investments import OwnershipLedger
from app.models.liquidity import LpExitRequest, LpPosition
from app.models.prices import PropertyPrice, PropertyValuation
from app.models.secondary import SecondaryTrade
from app.models.transfers import Transfer
from app.services import property_service
from app.services.control.access import PERSONAL, Staff
from app.services.control.export import csv_download
from app.services.control.properties import is_test_listing
from app.services.control.sql import among

AREA = "properties"
LIST_MAX = 500  # newest first; the total says when there are more
_BOUGHT = (InvestmentStatus.confirmed, InvestmentStatus.active, InvestmentStatus.completed)
_PLAN_STARTED = ("active", "completed")
_ZERO = decimal.Decimal("0")


def _money(v: decimal.Decimal | None) -> str | None:
    return None if v is None else str(decimal.Decimal(v).quantize(decimal.Decimal("0.01")))


def _iso(v: Any) -> str | None:
    return v.isoformat() if v is not None else None


async def _property(session: AsyncSession, staff: Staff, property_id: str) -> Property:
    staff.require(AREA)
    try:
        pid = uuid.UUID(property_id)
    except ValueError as exc:
        raise AppError("CC_NOT_FOUND", "No such property.", status_code=404) from exc
    p = await session.get(Property, pid)
    if p is None:
        raise AppError("CC_NOT_FOUND", "No such property.", status_code=404)
    return p


async def _users(session: AsyncSession, ids: set[uuid.UUID | None]) -> dict[uuid.UUID, User]:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    return {u.id: u for u in await session.scalars(select(User).where(among(User.id, ids)))}


def _person(staff: Staff, users: dict[uuid.UUID, User], uid: uuid.UUID | None) -> dict | None:
    u = users.get(uid) if uid else None
    if u is None:
        return None if uid is None else {"id": str(uid), "name": None, "email": None}
    return {
        "id": str(u.id),
        "name": staff.show(u.full_name, PERSONAL),
        "email": staff.show(u.email, PERSONAL, "email"),
    }


def _status(p: Property) -> str:
    return str(p.status.value if hasattr(p.status, "value") else p.status)


# --------------------------------------------------------------------------- overview
async def overview(session: AsyncSession, staff: Staff, property_id: str) -> dict[str, Any]:
    p = await _property(session, staff, property_id)
    await property_service.attach_live_investors(session, [p])
    dev = await session.get(SavedDeveloper, p.developer_id) if p.developer_id else None
    proj = await session.get(Project, p.project_id) if p.project_id else None
    owners = await _users(session, {p.owner_id})
    per_holder = (
        select(func.sum(OwnershipLedger.units).label("u"))
        .where(OwnershipLedger.property_id == p.id)
        .group_by(OwnershipLedger.user_id)
        .having(func.sum(OwnershipLedger.units) > 0)
        .subquery()
    )
    holders, held_units = (
        await session.execute(select(func.count(), func.coalesce(func.sum(per_holder.c.u), 0)))
    ).one()
    docs = list(
        await session.scalars(
            select(Document)
            .where(Document.property_id == p.id)
            .order_by(Document.type, Document.created_at.desc())
        )
    )
    valuations = list(
        await session.scalars(
            select(PropertyValuation)
            .where(PropertyValuation.property_id == p.id)
            .order_by(PropertyValuation.created_at.desc())
            .limit(50)
        )
    )
    return {
        "id": str(p.id),
        "title": p.title,
        "slug": p.slug,
        "location": p.location,
        "city": p.city,
        "country": p.country,
        "property_type": p.property_type,
        "model": p.model,
        "status": _status(p),
        "construction": p.construction_status,
        "expected_completion": _iso(p.expected_completion),
        "test": is_test_listing(p),
        "developer": None if dev is None else {"id": str(dev.id), "name": dev.name},
        "project": None
        if proj is None
        else {"id": str(proj.id), "name": proj.name, "stage": proj.stage},
        "owner": _person(staff, owners, p.owner_id),
        "spv": {
            "name": p.spv_name,
            "registration": p.spv_registration,
            "legal_structure": p.legal_structure,
        },
        "currency": p.currency,
        "total_value": _money(p.total_value),
        "approved_value": _money(p.approved_value),
        "approved_value_at": _iso(p.approved_value_at),
        "unit_price": _money(p.unit_price),
        "minimum_investment": _money(p.minimum_investment),
        "expected_yield": None if p.expected_yield is None else str(p.expected_yield),
        "total_return": None if p.total_return is None else str(p.total_return),
        "created_at": _iso(p.created_at),
        "reviewed_at": _iso(p.reviewed_at),
        # REQ-044: what was offered, sold and is left, and who bought and holds it
        "dealings": {
            "units_offered": p.total_units,
            "units_sold": getattr(p, "_sold_units", 0),
            "units_for_sale": p.available_units,
            "buyers": getattr(p, "_live_investors", 0),
            # the site's card shows the larger of the counted figure and this one
            "entered_investors": p.entered_investors,
            "holders": int(holders or 0),
            "units_held": int(held_units or 0),
        },
        "documents": [
            {
                "id": str(d.id),
                "type": d.type,
                "title": d.title,
                "issuer": d.issuer,
                "issued_on": _iso(d.issued_on),
                "added_at": _iso(d.created_at),
                "investor_document": d.user_id is not None or d.investment_id is not None,
            }
            for d in docs
        ],
        "valuations": [_valuation(v) for v in valuations],
    }


def _valuation(v: PropertyValuation) -> dict[str, Any]:
    return {
        "id": str(v.id),
        "value": _money(v.value),
        "valued_on": _iso(v.valued_on),
        "report_date": v.report_date_text,
        "provider": v.provider,
        "source": v.source,
        "document_id": str(v.document_id) if v.document_id else None,
        "added_at": _iso(v.created_at),
    }


# --------------------------------------------------------------------------- buyers
def _real_person(uid_col: Any) -> Any:
    """Not a test account's (DF-02)."""
    return ~select(User.id).where(User.id == uid_col, User.is_test.is_(True)).exists()


async def buyers(
    session: AsyncSession, staff: Staff, property_id: str, *, include_test: bool = False
) -> dict[str, Any]:
    """REQ-045: every purchase from the listing and every installment plan started on it. A test
    account's are left out unless asked for (AC-18); the site's card counts them, so how many
    were left out is said, and the card's figure is the overview's "Buyers"."""
    p = await _property(session, staff, property_id)
    bought = and_(Investment.property_id == p.id, Investment.status.in_(_BOUGHT))
    started = and_(InstallmentPlan.property_id == p.id, InstallmentPlan.status.in_(_PLAN_STARTED))
    every = (
        select(Investment.user_id.label("uid"))
        .where(bought)
        .union_all(select(InstallmentPlan.investor_id.label("uid")).where(started))
        .subquery()
    )
    test_people = int(
        await session.scalar(
            select(func.count(func.distinct(every.c.uid))).where(~_real_person(every.c.uid))
        )
        or 0
    )
    if not include_test:
        bought = and_(bought, _real_person(Investment.user_id))
        started = and_(started, _real_person(InstallmentPlan.investor_id))
    total_inv = int(await session.scalar(select(func.count(Investment.id)).where(bought)) or 0)
    total_plan = int(
        await session.scalar(select(func.count(InstallmentPlan.id)).where(started)) or 0
    )
    invs = list(
        await session.scalars(
            select(Investment).where(bought).order_by(Investment.created_at.desc()).limit(LIST_MAX)
        )
    )
    plans = list(
        await session.scalars(
            select(InstallmentPlan)
            .where(started)
            .order_by(InstallmentPlan.created_at.desc())
            .limit(LIST_MAX)
        )
    )
    users = await _users(session, {i.user_id for i in invs} | {x.investor_id for x in plans})
    rows = [
        {
            "kind": "purchase",
            "id": str(i.id),
            "buyer": _person(staff, users, i.user_id),
            "units": i.units,
            "amount": _money(i.amount),
            "charged": _money(i.total_charged),
            "method": None
            if i.payment_method is None
            else str(getattr(i.payment_method, "value", i.payment_method)),
            "status": str(getattr(i.status, "value", i.status)),
            "at": _iso(i.created_at),
        }
        for i in invs
    ] + [
        {
            "kind": "plan",
            "id": str(x.id),
            "buyer": _person(staff, users, x.investor_id),
            "units": x.units_total,
            "amount": _money(x.unit_price * x.units_total - (x.discount_amount or _ZERO)),
            "charged": None,
            "method": x.payment_method,
            "status": x.status,
            "at": _iso(x.created_at),
        }
        for x in plans
    ]
    rows.sort(key=lambda r: r["at"] or "", reverse=True)
    both = (
        select(Investment.user_id.label("uid"))
        .where(bought)
        .union_all(select(InstallmentPlan.investor_id.label("uid")).where(started))
        .subquery()
    )
    people = await session.scalar(select(func.count(func.distinct(both.c.uid))))
    return {
        "purchases": total_inv,
        "plans": total_plan,
        "total": total_inv + total_plan,
        # different people (one who bought twice is one); with the test accounts left out
        # here, the overview's "Buyers" (the card's count) is this plus test_people
        "people": int(people or 0),
        "include_test": include_test,
        "test_people": test_people,
        "rows": rows[:LIST_MAX],
    }


# --------------------------------------------------------------------------- overdue
async def overdue(session: AsyncSession, staff: Staff, property_id: str) -> dict[str, Any]:
    """REQ-046: installments of running plans that are late, as ``overdue_payments`` decides:
    missed, or due before today and still unpaid (one due today is not late yet)."""
    p = await _property(session, staff, property_id)
    today = dt.datetime.now(dt.UTC).date()
    late = and_(
        InstallmentPayment.status != "paid",
        or_(InstallmentPayment.status == "overdue", InstallmentPayment.due_date < today),
    )
    q = (
        select(InstallmentPayment, InstallmentPlan)
        .join(InstallmentPlan, InstallmentPlan.id == InstallmentPayment.plan_id)
        .where(InstallmentPlan.property_id == p.id, InstallmentPlan.status == "active", late)
    )
    sub = q.subquery()
    total, amount, plans = (
        await session.execute(
            select(
                func.count(),
                func.coalesce(func.sum(sub.c.total_amount), 0),
                func.count(func.distinct(sub.c.plan_id)),
            )
        )
    ).one()
    rows = (
        await session.execute(
            q.order_by(InstallmentPayment.due_date, InstallmentPayment.seq).limit(LIST_MAX)
        )
    ).all()
    users = await _users(session, {plan.investor_id for _pay, plan in rows})
    return {
        "total": int(total or 0),
        "amount": _money(decimal.Decimal(amount or 0)),
        "plans": int(plans or 0),
        "rows": [
            {
                "id": str(pay.id),
                "plan_id": str(plan.id),
                "investor": _person(staff, users, plan.investor_id),
                "seq": pay.seq,
                "kind": pay.kind,
                "due_date": _iso(pay.due_date),
                "days_late": max(0, (today - pay.due_date).days),
                "amount": _money(pay.total_amount),
                "status": pay.status,
                "reminded_at": _iso(pay.reminder_sent_at),
            }
            for pay, plan in rows
        ],
    }


# --------------------------------------------------------------------------- transfers
async def transfers(session: AsyncSession, staff: Staff, property_id: str) -> dict[str, Any]:
    p = await _property(session, staff, property_id)
    cond = Transfer.property_id == p.id
    total = int(await session.scalar(select(func.count(Transfer.id)).where(cond)) or 0)
    rows = list(
        await session.scalars(
            select(Transfer).where(cond).order_by(Transfer.created_at.desc()).limit(LIST_MAX)
        )
    )
    users = await _users(session, {t.sender_id for t in rows} | {t.recipient_id for t in rows})
    out = []
    for t in rows:
        to = _person(staff, users, t.recipient_id) or {
            "id": None,
            "name": staff.show(t.recipient_name, PERSONAL) if t.recipient_name else None,
            "email": staff.show(t.recipient_email, PERSONAL, "email"),
        }
        out.append(
            {
                "id": str(t.id),
                "reference": t.reference,
                "from": _person(staff, users, t.sender_id),
                "to": to,
                "asset": t.asset,
                "plan": t.plan_id is not None,
                "units": t.units,
                "unit_price": _money(t.unit_price),
                "fee": _money(t.fee),
                "status": t.status,
                "created_at": _iso(t.created_at),
                "delivered_at": _iso(t.delivered_at),
            }
        )
    return {"total": total, "rows": out}


# --------------------------------------------------------------------------- secondary
def _listings_on(p: Property):
    """Listings on the property: by its id, or by the purchase a listing was made from."""
    return or_(
        SecondaryListing.property_id == p.id,
        and_(
            SecondaryListing.property_id.is_(None),
            SecondaryListing.investment_id.in_(
                select(Investment.id).where(Investment.property_id == p.id)
            ),
        ),
    )


async def secondary(session: AsyncSession, staff: Staff, property_id: str) -> dict[str, Any]:
    p = await _property(session, staff, property_id)
    on = _listings_on(p)
    total_listings = int(
        await session.scalar(select(func.count(SecondaryListing.id)).where(on)) or 0
    )
    listings = list(
        await session.scalars(
            select(SecondaryListing)
            .where(on)
            .order_by(SecondaryListing.created_at.desc())
            .limit(LIST_MAX)
        )
    )
    tcond = SecondaryTrade.property_id == p.id
    # a plan position's trade carries only the cash paid for it: its value is kept apart
    units_only = SecondaryTrade.plan_id.is_(None)
    total_trades, units_traded, value_traded, plan_trades = (
        await session.execute(
            select(
                func.count(SecondaryTrade.id),
                func.coalesce(func.sum(SecondaryTrade.units), 0),
                func.coalesce(func.sum(SecondaryTrade.gross).filter(units_only), 0),
                func.count(SecondaryTrade.id).filter(~units_only),
            ).where(tcond)
        )
    ).one()
    active = await session.scalar(
        select(func.count(SecondaryListing.id)).where(on, SecondaryListing.status == "active")
    )
    trades = list(
        await session.scalars(
            select(SecondaryTrade)
            .where(tcond)
            .order_by(SecondaryTrade.created_at.desc())
            .limit(LIST_MAX)
        )
    )
    users = await _users(
        session,
        {x.seller_id for x in listings}
        | {t.seller_id for t in trades}
        | {t.buyer_id for t in trades},
    )
    return {
        "listings_total": total_listings,
        "active": int(active or 0),
        "plan_trades": int(plan_trades or 0),
        "trades_total": int(total_trades or 0),
        "units_traded": int(units_traded or 0),
        "value_traded": _money(decimal.Decimal(value_traded or 0)),
        "listings": [
            {
                "id": str(x.id),
                "seller": _person(staff, users, x.seller_id),
                "plan": x.plan_id is not None,
                "units": x.units_for_sale,
                "sold": x.units_for_sale - x.units_remaining,
                "price_per_unit": _money(x.price_per_unit),
                "status": x.status,
                "created_at": _iso(x.created_at),
                "sold_at": _iso(x.sold_at),
            }
            for x in listings
        ],
        "trades": [
            {
                "id": str(t.id),
                "listing_id": str(t.listing_id),
                "seller": _person(staff, users, t.seller_id),
                "buyer": _person(staff, users, t.buyer_id),
                "units": t.units,
                "price_per_unit": _money(t.price_per_unit),
                "gross": _money(t.gross),
                "fees": _money((t.resale_fee or _ZERO) + (t.seller_fee or _ZERO)),
                "liquidity_units": t.lp_units,
                "plan": t.plan_id is not None,
                "at": _iso(t.created_at),
            }
            for t in trades
        ],
    }


# --------------------------------------------------------------------------- liquidity
async def liquidity(session: AsyncSession, staff: Staff, property_id: str) -> dict[str, Any]:
    p = await _property(session, staff, property_id)
    rcond = LpExitRequest.property_id == p.id
    pcond = LpPosition.property_id == p.id
    total_requests = int(
        await session.scalar(select(func.count(LpExitRequest.id)).where(rcond)) or 0
    )
    total_positions = int(await session.scalar(select(func.count(LpPosition.id)).where(pcond)) or 0)
    units_bought = await session.scalar(
        select(func.coalesce(func.sum(LpPosition.units), 0)).where(pcond)
    )
    requests = list(
        await session.scalars(
            select(LpExitRequest)
            .where(rcond)
            .order_by(LpExitRequest.created_at.desc())
            .limit(LIST_MAX)
        )
    )
    positions = list(
        await session.scalars(
            select(LpPosition).where(pcond).order_by(LpPosition.created_at.desc()).limit(LIST_MAX)
        )
    )
    users = await _users(
        session, {r.seller_id for r in requests} | {x.lp_user_id for x in positions}
    )
    return {
        "requests_total": total_requests,
        "positions_total": total_positions,
        # every unit providers bought of it (some may since be resold)
        "units_bought_by_providers": int(units_bought or 0),
        "requests": [
            {
                "id": str(r.id),
                "seller": _person(staff, users, r.seller_id),
                "plan": r.plan_id is not None,
                "units": r.units,
                "filled": r.units - r.units_remaining,
                "unit_price": _money(r.unit_price_snapshot),
                "discount_pct": str(r.discount_pct_snapshot),
                "lp_price": _money(r.lp_price),
                "status": r.status,
                "created_at": _iso(r.created_at),
                "filled_at": _iso(r.filled_at),
            }
            for r in requests
        ],
        "positions": [
            {
                "id": str(x.id),
                "provider": _person(staff, users, x.lp_user_id),
                "units": x.units,
                "principal": _money(x.principal_amount),
                "unit_price": _money(x.unit_price_snapshot),
                "discount_pct": None if x.discount_pct is None else str(x.discount_pct),
                "liquidity_fee": _money(x.liquidity_fee),
                "status": x.status,
                "opened_at": _iso(x.created_at),
                "closed_at": _iso(x.closed_at),
            }
            for x in positions
        ],
    }


# --------------------------------------------------------------------------- prices
async def prices(session: AsyncSession, staff: Staff, property_id: str) -> dict[str, Any]:
    """REQ-047: the unit price and when each took effect, the valuations, and what the
    secondary market paid."""
    p = await _property(session, staff, property_id)
    history = list(
        await session.scalars(
            select(PropertyPrice)
            .where(PropertyPrice.property_id == p.id)
            .order_by(PropertyPrice.effective_from.desc(), PropertyPrice.created_at.desc())
            .limit(LIST_MAX)
        )
    )
    valuations = list(
        await session.scalars(
            select(PropertyValuation)
            .where(PropertyValuation.property_id == p.id)
            .order_by(PropertyValuation.created_at.desc())
            .limit(LIST_MAX)
        )
    )
    trades = (
        await session.execute(
            select(SecondaryTrade.created_at, SecondaryTrade.units, SecondaryTrade.price_per_unit)
            .where(SecondaryTrade.property_id == p.id)
            .order_by(SecondaryTrade.created_at.desc())
            .limit(LIST_MAX)
        )
    ).all()
    makers = await _users(session, {x.created_by for x in history})
    return {
        "currency": p.currency,
        "unit_price": _money(p.unit_price),
        "launch_price": _money(p.launch_price),
        "history": [
            {
                "id": str(x.id),
                "previous_price": _money(x.previous_price),
                "price": _money(x.price),
                "label": x.label,
                "note": x.note,
                "effective_from": _iso(x.effective_from),
                "set_at": _iso(x.created_at),
                "set_by": (
                    staff.show(makers[x.created_by].email, PERSONAL, "email")
                    if x.created_by in makers
                    else None
                ),
            }
            for x in history
        ],
        "valuations": [_valuation(v) for v in valuations],
        "trades": [
            {"at": _iso(at), "units": units, "price_per_unit": _money(price)}
            for at, units, price in trades
        ],
    }


# --------------------------------------------------------------------------- returns
async def returns(session: AsyncSession, staff: Staff, property_id: str) -> dict[str, Any]:
    """REQ-048: each distribution: collected (the pool), paid to the holders, the management
    fee, and what is left of the pool; the period and how many were paid. The expected figure
    is the listing's own expected yield; the realised one is the last 12 months' pool over the
    property's value."""
    p = await _property(session, staff, property_id)
    paid = (
        select(
            DistributionItem.distribution_id.label("d"),
            func.count(func.distinct(DistributionItem.user_id)).label("people"),
        )
        .group_by(DistributionItem.distribution_id)
        .subquery()
    )
    rows = (
        await session.execute(
            select(Distribution, paid.c.people)
            .outerjoin(paid, paid.c.d == Distribution.id)
            .where(Distribution.property_id == p.id)
            .order_by(Distribution.period_end.desc(), Distribution.created_at.desc())
            .limit(LIST_MAX)
        )
    ).all()
    year_ago = dt.datetime.now(dt.UTC).date() - dt.timedelta(days=365)
    last_year = await session.scalar(
        select(func.coalesce(func.sum(Distribution.gross_pool), 0)).where(
            Distribution.property_id == p.id,
            Distribution.kind == "rental",
            Distribution.status == "completed",
            Distribution.period_end > year_ago,
        )
    )
    rental = and_(
        Distribution.property_id == p.id,
        Distribution.kind == "rental",
        Distribution.status == "completed",
    )
    collected, paid_out, fee = (
        await session.execute(
            select(
                func.coalesce(func.sum(Distribution.gross_pool), 0),
                func.coalesce(func.sum(Distribution.total_net), 0),
                func.coalesce(func.sum(Distribution.total_management_fee), 0),
            ).where(rental)
        )
    ).one()
    realised = (
        (decimal.Decimal(last_year) / p.total_value * 100).quantize(decimal.Decimal("0.01"))
        if p.total_value
        else None
    )

    def left(d: Distribution) -> decimal.Decimal:
        return d.gross_pool - d.total_net - d.total_management_fee

    return {
        "currency": p.currency,
        "expected_yield": None if p.expected_yield is None else str(p.expected_yield),
        "realised_yield_12m": None if realised is None else str(realised),
        # the totals are the rental distributions paid (other kinds are listed, not added)
        "collected": _money(collected),
        "paid": _money(paid_out),
        "management_fee": _money(fee),
        "left": _money(collected - paid_out - fee),
        "rows": [
            {
                "id": str(d.id),
                "kind": d.kind,
                "period": d.period_key,
                "start": _iso(d.period_start),
                "end": _iso(d.period_end),
                "collected": _money(d.gross_pool),
                "paid": _money(d.total_net),
                "management_fee": _money(d.total_management_fee),
                "left": _money(left(d)),
                "beneficiaries": int(people or 0),
                "status": d.status,
                "completed_at": _iso(d.completed_at),
            }
            for d, people in rows
        ],
    }


TABS = {
    "buyers": buyers,
    "overdue": overdue,
    "transfers": transfers,
    "secondary": secondary,
    "liquidity": liquidity,
    "prices": prices,
    "returns": returns,
}


# --------------------------------------------------------------------------- downloads
def _who(p: dict | None) -> str:
    if not p:
        return ""
    return " · ".join(x for x in (p.get("name"), p.get("email")) if x) or (p.get("id") or "")


async def export_csv(
    session: AsyncSession,
    staff: Staff,
    property_id: str,
    tab: str,
    *,
    include_test: bool = False,
    ip: str | None = None,
) -> tuple[bytes, str]:
    """The buyers list, the price history or the distributions, as on screen (hidden the same
    way), with the property named on top; the download is logged."""
    staff.require_export(AREA)
    p = await _property(session, staff, property_id)
    if tab == "buyers":
        data = await buyers(session, staff, property_id, include_test=include_test)
        header = [
            "Kind",
            "Record id",
            "Buyer id",
            "Buyer",
            "Units",
            "Amount",
            "Paid by",
            "State",
            "Date (UTC)",
        ]
        rows = [
            [
                "Installment plan" if r["kind"] == "plan" else "Purchase",
                r["id"],
                (r["buyer"] or {}).get("id") or "",
                _who(r["buyer"]),
                r["units"],
                r["amount"] or "",
                r["method"] or "",
                r["status"],
                r["at"] or "",
            ]
            for r in data["rows"]
        ]
        title = f"Buyers of {p.title} ({p.id}), {p.currency}"
    elif tab == "prices":
        data = await prices(session, staff, property_id)
        header = ["Before", "After", "In effect from (UTC)", "Reason", "Set by", "Set at (UTC)"]
        rows = [
            [
                x["previous_price"],
                x["price"],
                x["effective_from"] or "",
                x["label"] or "",
                x["set_by"] or "",
                x["set_at"] or "",
            ]
            for x in data["history"]
        ]
        title = f"Unit price history of {p.title} ({p.id}), {p.currency}"
    elif tab == "returns":
        data = await returns(session, staff, property_id)
        header = [
            "Distribution id",
            "Kind",
            "Period start",
            "Period end",
            "Collected",
            "Paid to holders",
            "Management fee",
            "Left over",
            "Holders paid",
            "State",
        ]
        rows = [
            [
                r["id"],
                r["kind"],
                r["start"],
                r["end"],
                r["collected"],
                r["paid"],
                r["management_fee"],
                r["left"],
                r["beneficiaries"],
                r["status"],
            ]
            for r in data["rows"]
        ]
        title = f"Distributions of {p.title} ({p.id}), {p.currency}"
    else:
        raise AppError("CC_NOT_FOUND", "This tab has no download.", status_code=404)
    return await csv_download(
        session,
        staff,
        list_key=f"property_{tab}",
        title=title,
        entity_type="property",
        entity_id=str(p.id),
        filters_text=f"property={p.id}"
        + ("; test data included" if include_test and tab == "buyers" else ""),
        header=header,
        rows=rows,
        ip=ip,
    )
