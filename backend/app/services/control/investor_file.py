"""S-11: an investor's file in the Control Center, first tabs (P3-2).

* Overview (REQ-025): who they are, residence, contact, when they joined, account and identity
  state, how they signed up, their broker, and the figures the other tabs open.
* Investments (REQ-026, REQ-027): every purchase from a listing with its date, channel, units,
  price at the time, value, fees and what was charged; and how many different properties.
* Holdings (REQ-028): units held today per property, valued at today's unit price, and every
  unit movement in and out (sold, transferred, received, inherited).
* Installments (REQ-029): each plan with its down payment, next due, paid, still to pay and late.
  Lateness and what is left are read for a running plan only (an expired or cancelled plan has
  its unpaid payments cancelled, nothing is owed). A plan taken over from another investor
  says so, and the payments made before the takeover are marked as the previous holder's. A
  plan the investor handed on is no longer theirs: it shows in the new holder's file, and the
  units it moved show in the holdings.
* Returns (REQ-030): every distribution line paid to them. A distribution is stored only once it
  is paid (data dictionary, section 6), so there is no "still to pay" to show.

"Invested" counts every primary purchase as the data dictionary does (K-03, K-12): purchases from
a listing that went through, installment plans they started (at the plan's full value) and units
bought with reinvested returns.

The figures come from the services the investor's own pages use (``unit_movement_service``,
``installment_service.position_figures``), so the file and the investor's dashboard agree.
Names and contact details are shown as the person's role sees them (``Staff.show``); an
identity document number is never shown here (it stays with the verification provider).
"""

from __future__ import annotations

import decimal
import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, load_only

from app.core.errors import AppError
from app.models import Investment, KycVerification, Property, StaffMember, UserMfa, UserRole
from app.models.base import AppRole, InvestmentStatus
from app.models.broker import BrokerReferral
from app.models.distributions import Distribution, DistributionItem
from app.models.identity import User
from app.models.installments import InstallmentPayment, InstallmentPlan
from app.models.investments import OwnershipLedger
from app.services import installment_service, unit_movement_service
from app.services.control import sales_rule
from app.services.control.access import PERSONAL, Staff
from app.services.control.sql import among

AREA = "parties"
LIST_MAX = 500  # newest first; the total says when there are more
_REINVEST = ("reinvest", "family_reinvest")
_STAFF_ROLES = (AppRole.admin.value, AppRole.content_editor.value)
# what a movement names when the other party has no name (not a person: never hidden)
_NO_NAME = {"a family member", "a Capimax PropShare member", "a named person"}
_BOUGHT = (InvestmentStatus.confirmed, InvestmentStatus.active, InvestmentStatus.completed)
_ZERO = decimal.Decimal("0")


def _money(v: decimal.Decimal | None) -> str:
    return str((v or _ZERO).quantize(decimal.Decimal("0.01")))


def _iso(v: Any) -> str | None:
    return v.isoformat() if v is not None else None


async def _investor(session: AsyncSession, staff: Staff, investor_id: str) -> User:
    staff.require(AREA)
    try:
        uid = uuid.UUID(investor_id)
    except ValueError as exc:
        raise AppError("CC_NOT_FOUND", "No account with this id.", status_code=404) from exc
    user = await session.get(User, uid)
    if user is None:
        raise AppError("CC_NOT_FOUND", "No account with this id.", status_code=404)
    return user


async def _titles(session: AsyncSession, ids: set[uuid.UUID]) -> dict[uuid.UUID, Property]:
    if not ids:
        return {}
    rows = await session.scalars(
        select(Property)
        .options(load_only(Property.id, Property.title, Property.unit_price, Property.is_test))
        .where(among(Property.id, ids))
    )
    return {p.id: p for p in rows}


async def _primary(session: AsyncSession, user_id: uuid.UUID) -> dict[str, Any]:
    """What the investor bought first-hand: direct purchases, plans they started, reinvested
    units; per property, so the overview and the investments tab read the same."""
    by_property: dict[uuid.UUID, decimal.Decimal] = {}
    direct = (
        await session.execute(
            select(Investment.property_id, func.count(Investment.id), func.sum(Investment.amount))
            .where(Investment.user_id == user_id, Investment.status.in_(_BOUGHT))
            .group_by(Investment.property_id)
        )
    ).all()
    # the plans they started (K-03, ``sales_rule``): each with the parts taken out of it since,
    # whoever holds the plan now
    fams = sales_rule.family_sales(person=user_id).subquery()
    plans = (
        await session.execute(
            select(fams.c.pid, func.count(fams.c.root), func.sum(fams.c.amount)).group_by(
                fams.c.pid
            )
        )
    ).all()
    reinvest = (
        await session.execute(
            select(
                OwnershipLedger.property_id,
                func.count(OwnershipLedger.id),
                func.sum(OwnershipLedger.units * OwnershipLedger.unit_price),
            )
            .where(OwnershipLedger.user_id == user_id, OwnershipLedger.reason.in_(_REINVEST))
            .group_by(OwnershipLedger.property_id)
        )
    ).all()
    totals = {}
    for key, rows in (("direct", direct), ("plans", plans), ("reinvested", reinvest)):
        amount = _ZERO
        for pid, _n, value in rows:
            value = decimal.Decimal(value or 0)
            by_property[pid] = by_property.get(pid, _ZERO) + value
            amount += value
        totals[key] = {"count": sum(int(n) for _p, n, _v in rows), "amount": amount}
    return {"by_property": by_property, **totals}


async def _held(session: AsyncSession, user_id: uuid.UUID) -> dict[uuid.UUID, int]:
    rows = await session.execute(
        select(OwnershipLedger.property_id, func.sum(OwnershipLedger.units))
        .where(OwnershipLedger.user_id == user_id)
        .group_by(OwnershipLedger.property_id)
    )
    return {pid: int(units) for pid, units in rows.all() if units and units > 0}


async def overview(session: AsyncSession, staff: Staff, investor_id: str) -> dict[str, Any]:
    u = await _investor(session, staff, investor_id)
    roles = sorted(
        str(r) for r in await session.scalars(select(UserRole.role).where(UserRole.user_id == u.id))
    )
    kyc = (
        await session.execute(select(KycVerification).where(KycVerification.user_id == u.id))
    ).scalar_one_or_none()
    b = aliased(User)
    broker = (
        await session.execute(
            select(b.id, b.full_name, b.email, BrokerReferral.created_at)
            .join(b, b.id == BrokerReferral.broker_id)
            .where(BrokerReferral.client_id == u.id)
        )
    ).first()
    mfa = await session.scalar(
        select(UserMfa.enabled_at).where(UserMfa.user_id == u.id, UserMfa.secret_enc.is_not(None))
    )
    held = await _held(session, u.id)
    bought = await _primary(session, u.id)
    is_staff = (
        any(r in _STAFF_ROLES for r in roles)
        or (
            await session.scalar(
                select(StaffMember.user_id).where(StaffMember.user_id == u.id).limit(1)
            )
        )
        is not None
    )
    returns = await session.scalar(
        select(func.coalesce(func.sum(DistributionItem.net_amount), 0))
        .join(Distribution, Distribution.id == DistributionItem.distribution_id)
        .where(DistributionItem.user_id == u.id, Distribution.status == "completed")
    )
    return {
        "id": str(u.id),
        "name": staff.show(u.full_name, PERSONAL),
        "email": staff.show(u.email, PERSONAL, "email"),
        "phone": staff.show(u.phone, PERSONAL, "phone"),
        "country": u.country_of_residence,
        "joined_at": _iso(u.created_at),
        "source": u.signup_source,
        "roles": roles,
        # every account gets the investor role, staff too: a staff account is not an investor
        "investor": AppRole.investor.value in roles and not is_staff,
        "staff": is_staff,
        "closed": u.closed_at is not None,
        "closed_at": _iso(u.closed_at),
        # staff's free words; may name people (an estate closure)
        "closed_reason": staff.show(u.closed_reason, PERSONAL) if u.closed_at else None,
        "test": u.is_test,
        "two_factor": mfa is not None,
        "kyc": {
            "status": str(kyc.status) if kyc else "none",
            "submitted_at": _iso(kyc.submitted_at) if kyc else None,
            "verified_at": _iso(kyc.verified_at) if kyc else None,
            "provider": kyc.provider if kyc else None,
            "manual_review": bool(kyc.manual_review_required) if kyc else False,
            "rejection_reason": kyc.rejection_reason if kyc else None,
        },
        "broker": None
        if broker is None
        else {
            "id": str(broker[0]),
            "name": staff.show(broker[1], PERSONAL),
            "email": staff.show(broker[2], PERSONAL, "email"),
            "since": _iso(broker[3]),
        },
        "figures": {
            "purchases": bought["direct"]["count"],
            "properties_bought": len(bought["by_property"]),
            "invested": _money(
                bought["direct"]["amount"]
                + bought["plans"]["amount"]
                + bought["reinvested"]["amount"]
            ),
            "plans": bought["plans"]["count"],
            "properties_held": len(held),
            "units_held": sum(held.values()),
            "returns_paid": _money(returns),
        },
    }


async def investments(session: AsyncSession, staff: Staff, investor_id: str) -> dict[str, Any]:
    """Every purchase from a listing, newest first, the unfinished ones included (marked); the
    summary counts every primary purchase (plans started and reinvested units too)."""
    u = await _investor(session, staff, investor_id)
    total = await session.scalar(
        select(func.count(Investment.id)).where(Investment.user_id == u.id)
    )
    rows = list(
        await session.scalars(
            select(Investment)
            .where(Investment.user_id == u.id)
            .order_by(Investment.created_at.desc(), Investment.id)
            .limit(LIST_MAX)
        )
    )
    bought = await _primary(session, u.id)
    by_property = bought["by_property"]
    props = await _titles(session, {r.property_id for r in rows} | set(by_property))
    went_through = (
        await session.execute(
            select(
                func.coalesce(func.sum(Investment.amount), 0),
                func.coalesce(
                    func.sum(func.coalesce(Investment.total_charged, Investment.amount)), 0
                ),
            ).where(Investment.user_id == u.id, Investment.status.in_(_BOUGHT))
        )
    ).one()
    return {
        "summary": {
            "properties": [
                {
                    "id": str(pid),
                    "title": props[pid].title if pid in props else None,
                    "invested": _money(total),
                }
                for pid, total in sorted(by_property.items(), key=lambda kv: -kv[1])
            ],
            "invested": _money(sum((v for v in by_property.values()), _ZERO)),
            "direct": _money(went_through[0]),
            "charged": _money(went_through[1]),
            "plans": _money(bought["plans"]["amount"]),
            "reinvested": _money(bought["reinvested"]["amount"]),
        },
        "total": int(total or 0),
        "purchases": [
            {
                "id": str(r.id),
                "at": _iso(r.confirmed_at or r.created_at),
                "property_id": str(r.property_id),
                "property_title": props[r.property_id].title if r.property_id in props else None,
                "channel": r.confirmed_via or (str(r.payment_method) if r.payment_method else None),
                "units": r.units,
                "unit_price": _money(r.unit_price_snapshot)
                if r.unit_price_snapshot is not None
                else _money(r.amount / r.units if r.units else _ZERO),
                "value": _money(r.amount),
                "platform_fee": _money(r.platform_fee_amount),
                "charged": _money(r.total_charged or r.amount),
                "status": str(r.status),
                "went_through": r.status in _BOUGHT,
                "reference": r.payment_reference,
            }
            for r in rows
        ],
    }


async def holdings(session: AsyncSession, staff: Staff, investor_id: str) -> dict[str, Any]:
    """Units held today per property, valued at today's unit price, and every movement."""
    u = await _investor(session, staff, investor_id)
    held = await _held(session, u.id)
    props = await _titles(session, set(held))
    positions = []
    for pid, units in held.items():
        p = props.get(pid)
        price = p.unit_price if p is not None else _ZERO
        positions.append(
            {
                "property_id": str(pid),
                "title": p.title if p is not None else None,
                "test": bool(p is not None and p.is_test),
                "units": units,
                "unit_price": _money(price),
                "value": _money(price * units),
            }
        )
    positions.sort(key=lambda x: decimal.Decimal(x["value"]), reverse=True)
    moves = await unit_movement_service.list_for_user(session, u.id, limit=LIST_MAX)
    for m in moves["items"]:
        if m["counterparty"] not in _NO_NAME:
            m["counterparty"] = staff.show(m["counterparty"], PERSONAL)
    count = await session.scalar(
        select(func.count(OwnershipLedger.id)).where(OwnershipLedger.user_id == u.id)
    )
    return {
        "positions": positions,
        "value": _money(sum((decimal.Decimal(x["value"]) for x in positions), _ZERO)),
        "movements": moves["items"],
        "movements_shown": len(moves["items"]),
        "movements_total": max(int(count or 0), len(moves["items"])),
    }


async def installments(session: AsyncSession, staff: Staff, investor_id: str) -> dict[str, Any]:
    """Each plan with its schedule figures, as the investor's own plan page reads them."""
    u = await _investor(session, staff, investor_id)
    plans = list(
        await session.scalars(
            select(InstallmentPlan)
            .where(InstallmentPlan.investor_id == u.id)
            .order_by(InstallmentPlan.created_at.desc())
        )
    )
    props = await _titles(session, {p.property_id for p in plans})
    by_plan: dict[uuid.UUID, list[InstallmentPayment]] = {p.id: [] for p in plans}
    if plans:
        for pay in await session.scalars(
            select(InstallmentPayment)
            .where(among(InstallmentPayment.plan_id, list(by_plan)))
            .order_by(InstallmentPayment.plan_id, InstallmentPayment.seq)
        ):
            by_plan[pay.plan_id].append(pay)
    out = []
    for plan in plans:
        payments = by_plan[plan.id]
        prop = props.get(plan.property_id)
        price = prop.unit_price if prop is not None else plan.unit_price
        running = plan.status == "active"
        f = installment_service.position_figures(plan, payments, price)
        down = next((p for p in payments if p.kind == "downpayment"), None)
        # an expired or cancelled plan owes nothing: its unpaid payments were cancelled
        late = installment_service.overdue_payments(payments) if running else []
        taken = await installment_service.holder_entry(session, plan)
        since = taken[0] if taken else None
        out.append(
            {
                "id": str(plan.id),
                "property_id": str(plan.property_id),
                "property_title": prop.title if prop is not None else None,
                "status": plan.status,
                "started_at": _iso(plan.created_at),
                "taken_over_at": _iso(since),
                "entry_price": _money(taken[1]) if taken else None,
                "part_of_another": plan.parent_plan_id is not None,
                "units": plan.units_total,
                "vested_units": plan.vested_units,
                "unit_price": _money(plan.unit_price),
                "down_payment": None
                if down is None
                else {
                    "amount": _money(down.total_amount),
                    "pct": plan.down_payment_pct,
                    "status": down.status,
                    "paid_at": _iso(down.paid_at),
                },
                "paid": _money(f["paid_principal"]),
                "remaining": _money(f["remaining_principal"] if running else _ZERO),
                "remaining_fees": _money(f["remaining_fees"] if running else _ZERO),
                "next_due": _iso(f["next_due"]) if running else None,
                "installments_left": f["installments_left"] if running else 0,
                "late": len(late),
                "late_amount": _money(sum((p.total_amount for p in late), _ZERO)),
                "schedule": [
                    {
                        # the id its wallet entry names (source installment_payment)
                        "id": str(p.id),
                        "seq": p.seq,
                        "kind": p.kind,
                        "due_date": _iso(p.due_date),
                        "amount": _money(p.total_amount),
                        "status": p.status,
                        "paid_at": _iso(p.paid_at),
                        "late": p in late,
                        # paid before the takeover: the previous holder paid it
                        "by_previous_holder": bool(
                            since and p.paid_at is not None and p.paid_at < since
                        ),
                    }
                    for p in payments
                ],
            }
        )
    return {"plans": out}


async def returns(session: AsyncSession, staff: Staff, investor_id: str) -> dict[str, Any]:
    """Every distribution line paid to this investor (a run is stored once it is paid)."""
    u = await _investor(session, staff, investor_id)
    rows = (
        await session.execute(
            select(DistributionItem, Distribution)
            .join(Distribution, Distribution.id == DistributionItem.distribution_id)
            .where(DistributionItem.user_id == u.id)
            .order_by(
                Distribution.period_end.desc(),
                Distribution.period_key.desc(),
                DistributionItem.created_at.desc(),
            )
        )
    ).all()
    props = await _titles(session, {d.property_id for _i, d in rows})
    lines = [
        {
            "id": str(i.id),
            "property_id": str(d.property_id),
            "property_title": props[d.property_id].title if d.property_id in props else None,
            "kind": d.kind,
            "period": d.period_key,
            "period_start": _iso(d.period_start),
            "period_end": _iso(d.period_end),
            "units": i.units,
            "gross": _money(i.gross_amount),
            "management_fee": _money(i.management_fee),
            "net": _money(i.net_amount),
            "paid": d.status == "completed",
            "wallet_entry": str(i.transaction_id) if i.transaction_id else None,
        }
        for i, d in rows
    ]
    paid = sum((decimal.Decimal(x["net"]) for x in lines if x["paid"]), _ZERO)
    return {"lines": lines, "paid": _money(paid)}
