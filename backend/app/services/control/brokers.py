"""Brokers, their referrals and commissions (S-24 / S-25 / S-26).

A broker is anyone holding the broker role, or anyone a referral, a code, a lead or a
commission names as the broker. Referrals are split as the client asked (REQ-054): investors
(the people who signed up with the broker's code, ``broker_referrals``) and properties (the
listings and projects the broker brought, ``broker_leads``). A client the broker invited who
has not signed up yet is listed with them, marked "invited"; cancelled invitations apart.

Commissions follow DF-09 (``accrued -> approved -> paid``). The owner kept them instant, so
every commission is paid into the broker's wallet when the purchase or the installment is
confirmed: its settlement is that wallet entry, then the broker's withdrawals (number, date,
account, bank reference), which the statement lists for a role that sees finance (REQ-057).
Wallet and withdrawal figures stay behind the finance area, as in the investor file.

Test data (DF-02) is left out unless asked for: test brokers, and the referrals and
commissions of test clients. A period, when given, reads referrals, leads, commissions and
withdrawals made in it. Every amount is USD (Q-06).
"""

from __future__ import annotations

import datetime as dt
import decimal
import uuid
from dataclasses import dataclass, replace
from typing import Any

from sqlalchemy import Select, and_, func, select, union
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models import (
    BrokerCode,
    BrokerCommission,
    BrokerLead,
    BrokerReferral,
    Investment,
    Property,
    UserRole,
    Wallet,
)
from app.models.base import AppRole, InvestmentStatus
from app.models.distributions import Distribution, DistributionItem
from app.models.identity import User
from app.models.installments import InstallmentPayment, InstallmentPlan
from app.models.payout_methods import UserBankAccount, UserCryptoWallet
from app.models.withdrawals import Withdrawal
from app.services.control import sales_rule
from app.services.control.access import BANK, PERSONAL, Staff
from app.services.control.dates import day_after
from app.services.control.export import check_size, csv_download
from app.services.control.investor_activity import bank_label, crypto_label
from app.services.control.investor_file import _iso, _money
from app.services.control.sql import among

AREA = "parties"
FINANCE = "finance"
CURRENCY = "USD"  # every commission and wallet amount (Q-06)
LIST_MAX = 500
PERIOD_MAX_DAYS = 3660
_ZERO = decimal.Decimal(0)
STATES = ("accrued", "approved", "paid")
STATE_LABEL = {"accrued": "Accrued", "approved": "Approved", "paid": "Paid"}
EVENT_LABEL = {
    "investment": "Purchase",
    "installment_payment": "Installment paid",
    "investment_platform_fee": "Purchase (platform fee, before 2026-10-28)",
    "distribution_mgmt_fee": "Distribution (management fee, before 2026-10-28)",
}
_BOUGHT = (InvestmentStatus.confirmed, InvestmentStatus.active, InvestmentStatus.completed)
_IN_PROGRESS = ("pending_review", "approved", "processing")


@dataclass(frozen=True)
class Scope:
    """What the figures read: test data or not, and the period (both ends whole UTC days)."""

    include_test: bool = False
    lo: dt.datetime | None = None
    hi: dt.datetime | None = None

    def within(self, col):
        cond = []
        if self.lo is not None:
            cond.append(col >= self.lo)
        if self.hi is not None:
            cond.append(col < self.hi)
        return and_(*cond) if cond else and_(True)

    def text(self) -> str:
        parts = ["test data included" if self.include_test else "test data left out"]
        if self.lo or self.hi:
            first = self.lo.date().isoformat() if self.lo else "the start"
            last = (self.hi - dt.timedelta(days=1)).date().isoformat() if self.hi else "today"
            parts.append(f"from {first} to {last}")
        return ", ".join(parts)


def scope(
    include_test: bool = False, start: dt.date | None = None, end: dt.date | None = None
) -> Scope:
    if start and end and (start > end or (end - start).days > PERIOD_MAX_DAYS):
        raise AppError("CC_BAD_FILTER", "The period is not valid.", status_code=422)
    lo = dt.datetime.combine(start, dt.time.min, dt.UTC) if start else None
    hi = day_after(end) if end else None
    return Scope(include_test=include_test, lo=lo, hi=hi)


def _real(col, sc: Scope):
    """A client who is not a test account (unless test data is asked for)."""
    if sc.include_test:
        return and_(True)
    return col.not_in(select(User.id).where(User.is_test.is_(True)))


def _broker_ids():
    """Everyone who is a broker: the role, or named as one anywhere."""
    return union(
        select(UserRole.user_id.label("uid")).where(UserRole.role == AppRole.broker),
        select(BrokerReferral.broker_id),
        select(BrokerCode.broker_id),
        select(BrokerLead.broker_id),
        select(BrokerCommission.broker_id),
    ).subquery()


def _brokers_cond(sc: Scope) -> list:
    ids = _broker_ids()
    cond = [User.id.in_(select(ids.c.uid))]
    if not sc.include_test:
        cond.append(User.is_test.is_(False))
    return cond


def _person(staff: Staff, u: User | None) -> dict | None:
    if u is None:
        return None
    return {
        "id": str(u.id),
        "name": staff.show(u.full_name, PERSONAL),
        "email": staff.show(u.email, PERSONAL, "email"),
    }


def _account(u: User) -> str:
    return "closed" if u.closed_at is not None else "active"


def _rate(v: decimal.Decimal) -> str:
    """A rate as people read it: 2, 1.5 (never 2.000)."""
    return format(v.normalize(), "f")


async def _users(session: AsyncSession, ids: set) -> dict[uuid.UUID, User]:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    return {u.id: u for u in await session.scalars(select(User).where(among(User.id, ids)))}


async def _broker(session: AsyncSession, staff: Staff, broker_id: str) -> User:
    staff.require(AREA)
    try:
        bid = uuid.UUID(broker_id)
    except ValueError as exc:
        raise AppError("CC_NOT_FOUND", "No such broker.", status_code=404) from exc
    ids = _broker_ids()
    if not await session.scalar(select(ids.c.uid).where(ids.c.uid == bid)):
        raise AppError("CC_NOT_FOUND", "No such broker.", status_code=404)
    u = await session.get(User, bid)
    if u is None:
        raise AppError("CC_NOT_FOUND", "No such broker.", status_code=404)
    return u


def _require_download(staff: Staff) -> None:
    """A broker statement is the parties' and finance's report (roles matrix): the download
    right on either; reading a broker still needs the parties area."""
    staff.require_export_any(AREA, FINANCE)


# --------------------------------------------------------------------------- figures
async def _figures(session: AsyncSession, ids: Select | list, sc: Scope) -> dict[uuid.UUID, dict]:
    """Per broker: referrals split investors / properties, invited, and the commissions by
    state (K-27), each from SQL over all rows in scope. ``ids``: the brokers (a query or a
    list)."""
    keys = list(await session.scalars(ids)) if isinstance(ids, Select) else list(ids)
    out: dict[uuid.UUID, dict] = {
        i: {
            "investors": 0,
            "invited": 0,
            "cancelled_invitations": 0,
            "properties": 0,
            "codes": [],
            "commissions": {s: "0.00" for s in STATES},
            "commission_count": 0,
            "basis": "0.00",
            "remaining": "0.00",
        }
        for i in keys
    }
    if not keys:
        return out
    which = ids if isinstance(ids, Select) else keys
    for bid, n in await session.execute(
        select(BrokerReferral.broker_id, func.count(BrokerReferral.id))
        .where(
            among(BrokerReferral.broker_id, which),
            _real(BrokerReferral.client_id, sc),
            sc.within(BrokerReferral.created_at),
        )
        .group_by(BrokerReferral.broker_id)
    ):
        out[bid]["investors"] = int(n)
    for bid, kind, status, n in await session.execute(
        select(BrokerLead.broker_id, BrokerLead.kind, BrokerLead.status, func.count(BrokerLead.id))
        .where(among(BrokerLead.broker_id, which), sc.within(BrokerLead.created_at))
        .group_by(BrokerLead.broker_id, BrokerLead.kind, BrokerLead.status)
    ):
        f = out[bid]
        if kind != "client":
            f["properties"] += int(n)
        elif status == "invited":
            f["invited"] += int(n)
        elif status == "cancelled":
            f["cancelled_invitations"] += int(n)
    for bid, code in await session.execute(
        select(BrokerCode.broker_id, BrokerCode.code)
        .where(among(BrokerCode.broker_id, which))
        .order_by(BrokerCode.created_at)
    ):
        out[bid]["codes"].append(code)
    for bid, state, total, basis, n in await session.execute(
        select(
            BrokerCommission.broker_id,
            BrokerCommission.status,
            func.sum(BrokerCommission.commission_amount),
            func.sum(BrokerCommission.revenue_amount),
            func.count(BrokerCommission.id),
        )
        .where(
            among(BrokerCommission.broker_id, which),
            _real(BrokerCommission.client_id, sc),
            sc.within(BrokerCommission.created_at),
        )
        .group_by(BrokerCommission.broker_id, BrokerCommission.status)
    ):
        f = out[bid]
        f["commissions"][state] = _money(total)
        f["commission_count"] += int(n)
        f["basis"] = _money(decimal.Decimal(f["basis"]) + (basis or _ZERO))
    for f in out.values():
        c = f["commissions"]
        # due but not paid yet: accrued + approved (none today: the owner kept them instant)
        f["remaining"] = _money(decimal.Decimal(c["accrued"]) + decimal.Decimal(c["approved"]))
    return out


# --------------------------------------------------------------------------- S-24 list
async def brokers(session: AsyncSession, staff: Staff, sc: Scope | None = None) -> dict:
    staff.require(AREA)
    sc = sc or Scope()
    cond = _brokers_cond(sc)
    total = int(await session.scalar(select(func.count(User.id)).where(*cond)) or 0)
    users = list(
        await session.scalars(
            select(User).where(*cond).order_by(User.created_at.desc(), User.id).limit(LIST_MAX)
        )
    )
    # the totals read every broker in scope, not only the rows shown
    figures = await _figures(session, select(User.id).where(*cond), sc)
    totals = {s: _ZERO for s in STATES}
    for f in figures.values():
        for s in STATES:
            totals[s] += decimal.Decimal(f["commissions"][s])
    role = set(
        await session.scalars(
            select(UserRole.user_id).where(
                UserRole.role == AppRole.broker, among(UserRole.user_id, [u.id for u in users])
            )
        )
    )
    return {
        "currency": CURRENCY,
        "scope": sc.text(),
        "total": total,
        "with_referrals": sum(1 for f in figures.values() if f["investors"] or f["properties"]),
        "referrals": {
            "investors": sum(f["investors"] for f in figures.values()),
            "properties": sum(f["properties"] for f in figures.values()),
        },
        "commissions": {s: _money(v) for s, v in totals.items()},
        "remaining": _money(totals["accrued"] + totals["approved"]),
        "rows": [
            {
                **_person(staff, u),  # type: ignore[dict-item]
                "account": _account(u),
                "role": u.id in role,
                "test": bool(u.is_test),
                "joined_at": _iso(u.created_at),
                **figures[u.id],
            }
            for u in users
        ],
    }


# --------------------------------------------------------------------------- S-24 file
def _own(sc: Scope | None, u: User) -> Scope:
    """A broker's file in the period asked for; a test broker's own clients are its record."""
    sc = sc or Scope()
    return replace(sc, include_test=True) if u.is_test else sc


async def broker(
    session: AsyncSession, staff: Staff, broker_id: str, sc: Scope | None = None
) -> dict:
    u = await _broker(session, staff, broker_id)
    sc = _own(sc, u)
    f = (await _figures(session, [u.id], sc))[u.id]
    has_role = await session.scalar(
        select(UserRole.id).where(UserRole.user_id == u.id, UserRole.role == AppRole.broker)
    )
    settlement = None
    if staff.can_view(FINANCE):
        balance = await session.scalar(select(Wallet.balance).where(Wallet.user_id == u.id))
        done, done_n, moving, moving_n = (
            await session.execute(
                select(
                    func.coalesce(
                        func.sum(Withdrawal.amount).filter(Withdrawal.status == "completed"), 0
                    ),
                    func.count(Withdrawal.id).filter(Withdrawal.status == "completed"),
                    func.coalesce(
                        func.sum(Withdrawal.amount).filter(Withdrawal.status.in_(_IN_PROGRESS)), 0
                    ),
                    func.count(Withdrawal.id).filter(Withdrawal.status.in_(_IN_PROGRESS)),
                ).where(Withdrawal.user_id == u.id)
            )
        ).one()
        # the wallet as a whole: the commissions are paid into it, with anything else it holds
        settlement = {
            "wallet_balance": _money(balance),
            "withdrawn": _money(done),
            "withdrawals": int(done_n or 0),
            "in_progress": _money(moving),
            "withdrawals_in_progress": int(moving_n or 0),
        }
    return {
        **_person(staff, u),  # type: ignore[dict-item]
        "phone": staff.show(u.phone, PERSONAL, "phone"),
        "account": _account(u),
        "role": bool(has_role),
        "test": bool(u.is_test),
        "joined_at": _iso(u.created_at),
        "currency": CURRENCY,
        "scope": sc.text(),
        **f,
        # the wallet and its withdrawals are as they stand now, whatever the period
        "settlement": settlement,
    }


# --------------------------------------------------------------------------- S-25 referrals
async def _events(session: AsyncSession, rows: list[BrokerCommission]) -> dict[uuid.UUID, dict]:
    """What each commission came from: the purchase or installment, and its property."""
    by_type: dict[str, set[uuid.UUID]] = {}
    for c in rows:
        by_type.setdefault(c.revenue_event_type, set()).add(c.revenue_event_id)
    prop: dict[uuid.UUID, uuid.UUID | None] = {}
    inv = by_type.get("investment", set()) | by_type.get("investment_platform_fee", set())
    if inv:
        for i, p in await session.execute(
            select(Investment.id, Investment.property_id).where(among(Investment.id, inv))
        ):
            prop[i] = p
    if by_type.get("installment_payment"):
        for i, p in await session.execute(
            select(InstallmentPayment.id, InstallmentPlan.property_id)
            .join(InstallmentPlan, InstallmentPlan.id == InstallmentPayment.plan_id)
            .where(among(InstallmentPayment.id, by_type["installment_payment"]))
        ):
            prop[i] = p
    if by_type.get("distribution_mgmt_fee"):
        for i, p in await session.execute(
            select(DistributionItem.id, Distribution.property_id)
            .join(Distribution, Distribution.id == DistributionItem.distribution_id)
            .where(among(DistributionItem.id, by_type["distribution_mgmt_fee"]))
        ):
            prop[i] = p
    ids = {p for p in prop.values() if p}
    titles: dict = {}
    if ids:
        q = select(Property.id, Property.title).where(among(Property.id, ids))
        titles = dict((await session.execute(q)).all())
    return {
        c.id: {
            "property_id": str(prop[c.revenue_event_id]) if prop.get(c.revenue_event_id) else None,
            "property": titles.get(prop.get(c.revenue_event_id)),  # type: ignore[arg-type]
        }
        for c in rows
    }


async def _dealings(
    session: AsyncSession, clients: list[uuid.UUID]
) -> dict[uuid.UUID, tuple[int, decimal.Decimal]]:
    """What each referred investor did: purchases that went through and installment plans they
    started (their count and value, ``sales_rule``: a plan with the parts taken out of it since,
    at its full price, whoever holds it now), whether or not a commission came of it (a 0%
    rate)."""
    if not clients:
        return {}
    bought = select(Investment.user_id.label("uid"), Investment.amount.label("value")).where(
        among(Investment.user_id, clients), Investment.status.in_(_BOUGHT)
    )
    fams = sales_rule.family_sales(people=clients).subquery()
    planned = select(fams.c.uid, fams.c.amount.label("value"))
    both = bought.union_all(planned).subquery()
    return {
        uid: (int(n), v or _ZERO)
        for uid, n, v in await session.execute(
            select(both.c.uid, func.count(), func.sum(both.c.value)).group_by(both.c.uid)
        )
    }


async def referrals(
    session: AsyncSession, staff: Staff, broker_id: str, sc: Scope | None = None,
    *, limit: int | None = LIST_MAX,
) -> dict:  # fmt: skip
    u = await _broker(session, staff, broker_id)
    sc = _own(sc, u)
    rcond = [
        BrokerReferral.broker_id == u.id,
        _real(BrokerReferral.client_id, sc),
        sc.within(BrokerReferral.created_at),
    ]
    total_refs = int(await session.scalar(select(func.count(BrokerReferral.id)).where(*rcond)) or 0)
    q = select(BrokerReferral).where(*rcond).order_by(BrokerReferral.created_at.desc())
    refs = list(await session.scalars(q.limit(limit) if limit else q))
    clients = [r.client_id for r in refs]
    made: dict[uuid.UUID, tuple[decimal.Decimal, int]] = {}
    if clients:
        for cid, amount, n in await session.execute(
            select(
                BrokerCommission.client_id,
                func.sum(BrokerCommission.commission_amount),
                func.count(BrokerCommission.id),
            )
            .where(
                BrokerCommission.broker_id == u.id,
                among(BrokerCommission.client_id, clients),
                sc.within(BrokerCommission.created_at),
            )
            .group_by(BrokerCommission.client_id)
        ):
            made[cid] = (amount or _ZERO, int(n))
    dealt = await _dealings(session, clients)
    users = await _users(session, set(clients))
    codes = {
        c.id: c.code
        for c in await session.scalars(select(BrokerCode).where(BrokerCode.broker_id == u.id))
    }
    lcond = [BrokerLead.broker_id == u.id, sc.within(BrokerLead.created_at)]
    lead_counts = dict(
        (
            await session.execute(
                select(
                    func.concat(BrokerLead.kind, ":", BrokerLead.status), func.count(BrokerLead.id)
                )
                .where(*lcond)
                .group_by(BrokerLead.kind, BrokerLead.status)
            )
        ).all()
    )
    lq = select(BrokerLead).where(*lcond).order_by(BrokerLead.created_at.desc())
    leads = list(await session.scalars(lq.limit(limit) if limit else lq))
    lead_props = {
        p.id: p.title
        for p in await session.scalars(
            select(Property).where(
                among(Property.id, {x.property_id for x in leads if x.property_id})
            )
        )
    }

    def investor(r: BrokerReferral) -> dict:
        n, value = dealt.get(r.client_id, (0, _ZERO))
        commission, commissions = made.get(r.client_id, (_ZERO, 0))
        c = users.get(r.client_id)
        return {
            "id": str(r.id),
            "client": _person(staff, c),
            "code": codes.get(r.code_id) if r.code_id else None,
            "at": _iso(r.created_at),
            "state": "closed" if c and c.closed_at else ("dealt" if n else "signed_up"),
            "operations": n,
            "operations_value": _money(value),
            "commissions": commissions,
            "commission": _money(commission),
            "test": bool(c and c.is_test),
        }

    def lead(x: BrokerLead) -> dict:
        return {
            "id": str(x.id),
            "kind": x.kind,
            "state": x.status,
            # a property or project lead is named by the property; its contact is a person
            "name": staff.show(x.name, PERSONAL) if x.kind == "client" else x.name,
            "email": staff.show(x.email, PERSONAL, "email"),
            "phone": staff.show(x.phone, PERSONAL, "phone"),
            "client_id": str(x.client_id) if x.client_id else None,
            "property_id": str(x.property_id) if x.property_id else None,
            "property": lead_props.get(x.property_id) if x.property_id else None,  # type: ignore[arg-type]
            "at": _iso(x.created_at),
            "decided_at": _iso(x.decided_at),
        }

    count = lambda pred: sum(n for k, n in lead_counts.items() if pred(*k.split(":")))  # noqa: E731
    return {
        "currency": CURRENCY,
        "investors_total": total_refs,
        "investors": [investor(r) for r in refs],
        "invited_total": count(lambda k, s: k == "client" and s == "invited"),
        "invited": [lead(x) for x in leads if x.kind == "client" and x.status == "invited"],
        "cancelled_total": count(lambda k, s: k == "client" and s == "cancelled"),
        "cancelled": [lead(x) for x in leads if x.kind == "client" and x.status == "cancelled"],
        "properties_total": count(lambda k, s: k != "client"),
        "properties": [lead(x) for x in leads if x.kind != "client"],
    }


# --------------------------------------------------------------------------- S-26 commissions
async def commissions(
    session: AsyncSession, staff: Staff, broker_id: str, *, state: str | None = None,
    sc: Scope | None = None, limit: int | None = LIST_MAX,
) -> dict:  # fmt: skip
    u = await _broker(session, staff, broker_id)
    sc = _own(sc, u)
    if state is not None and state not in STATES:
        raise AppError("CC_BAD_FILTER", "Unknown commission state.", status_code=422)
    cond = [
        BrokerCommission.broker_id == u.id,
        _real(BrokerCommission.client_id, sc),
        sc.within(BrokerCommission.created_at),
    ]
    if state:
        cond.append(BrokerCommission.status == state)
    total = int(await session.scalar(select(func.count(BrokerCommission.id)).where(*cond)) or 0)
    q = (
        select(BrokerCommission)
        .where(*cond)
        .order_by(BrokerCommission.created_at.desc(), BrokerCommission.id)
    )
    rows = list(await session.scalars(q.limit(limit) if limit else q))
    events = await _events(session, rows)
    users = await _users(session, {c.client_id for c in rows})
    return {
        "currency": CURRENCY,
        "state": state,
        "total": total,
        "rows": [
            {
                "id": str(c.id),
                "client": _person(staff, users.get(c.client_id)),
                "event": c.revenue_event_type,
                "event_id": str(c.revenue_event_id),
                **events[c.id],
                "basis": _money(c.revenue_amount),
                "rate": _rate(c.commission_rate),
                "amount": _money(c.commission_amount),
                "state": c.status,
                "approved_at": _iso(c.approved_at),
                "paid_at": _iso(c.paid_at),
                # paid into the wallet: the entry that carried it
                "wallet_entry": str(c.transaction_id) if c.transaction_id else None,
                "at": _iso(c.created_at),
            }
            for c in rows
        ],
    }


# --------------------------------------------------------------------------- downloads
def _who(p: dict | None) -> str:
    return " · ".join(x for x in ((p or {}).get("name"), (p or {}).get("email")) if x)


async def statement_csv(
    session: AsyncSession, staff: Staff, broker_id: str, *, sc: Scope | None = None,
    state: str | None = None, ip: str | None = None,
) -> tuple[bytes, str]:  # fmt: skip
    """R-11: one broker's referrals, commissions and settlements, in one sheet, in full (no
    page cap; the size guard applies). The withdrawals only for a role that sees finance."""
    _require_download(staff)
    u = await _broker(session, staff, broker_id)
    sc = _own(sc, u)
    # the size guard first, on the counts, before anything is loaded in full
    r1 = await referrals(session, staff, broker_id, sc, limit=1)
    c1 = await commissions(session, staff, broker_id, state=state, sc=sc, limit=1)
    n_wd = (
        int(
            await session.scalar(
                select(func.count(Withdrawal.id)).where(
                    Withdrawal.user_id == u.id, sc.within(Withdrawal.created_at)
                )
            )
            or 0
        )
        if staff.can_view(FINANCE)
        else 0
    )
    check_size(
        r1["investors_total"] + r1["invited_total"] + r1["cancelled_total"]
        + r1["properties_total"] + c1["total"] + n_wd
    )  # fmt: skip
    refs = await referrals(session, staff, broker_id, sc, limit=None)
    coms = await commissions(session, staff, broker_id, state=state, sc=sc, limit=None)
    wds: list[Withdrawal] = []
    labels: dict[uuid.UUID, str] = {}
    if staff.can_view(FINANCE):
        wds = list(
            await session.scalars(
                select(Withdrawal)
                .where(Withdrawal.user_id == u.id, sc.within(Withdrawal.created_at))
                .order_by(Withdrawal.created_at.desc())
            )
        )
        banks = {w.bank_account_id for w in wds if w.bank_account_id}
        cryptos = {w.crypto_wallet_id for w in wds if w.crypto_wallet_id}
        if banks:
            for b in await session.scalars(
                select(UserBankAccount).where(among(UserBankAccount.id, banks))
            ):
                labels[b.id] = bank_label(staff, b)
        if cryptos:
            for c in await session.scalars(
                select(UserCryptoWallet).where(among(UserCryptoWallet.id, cryptos))
            ):
                labels[c.id] = crypto_label(staff, c)
    header = [
        "Section",
        "Record id",
        "Date (UTC)",
        "Party",
        "Property",
        "Kind",
        "State",
        "Basis (USD)",
        "Rate %",
        "Amount (USD)",
        "Paid / done (UTC)",
        "Wallet entry / account",
        "Bank reference",
    ]
    rows: list[list[Any]] = []
    for r in refs["investors"]:
        rows.append(
            ["Investor referral", r["id"], r["at"], _who(r["client"]), "", r["code"] or "",
             r["state"], r["operations_value"], "", r["commission"], "", "", ""]
        )  # fmt: skip
    for x in refs["invited"] + refs["cancelled"] + refs["properties"]:
        rows.append(
            ["Invited client" if x["kind"] == "client" else "Property referral", x["id"], x["at"],
             x["name"] or "", x["property"] or "", x["kind"], x["state"], "", "", "",
             x["decided_at"] or "", "", ""]
        )  # fmt: skip
    for c in coms["rows"]:
        rows.append(
            ["Commission", c["id"], c["at"], _who(c["client"]), c["property"] or "",
             EVENT_LABEL.get(c["event"], c["event"]), STATE_LABEL.get(c["state"], c["state"]),
             c["basis"], c["rate"], c["amount"], c["paid_at"] or "", c["wallet_entry"] or "", ""]
        )  # fmt: skip
    for w in wds:
        account = labels.get(w.bank_account_id or w.crypto_wallet_id)  # type: ignore[arg-type]
        rows.append(
            ["Withdrawal", w.reference or str(w.id), _iso(w.created_at), "", "", w.method,
             w.status, "", "", _money(w.amount), _iso(w.completed_at) or "",
             account or staff.show(w.destination_label, BANK) or "", w.transfer_reference or ""]
        )  # fmt: skip
    check_size(len(rows))
    name = staff.show(u.full_name or u.email or str(u.id), PERSONAL)
    filters = f"broker={u.id}, {sc.text()}" + (f", commission state={state}" if state else "")
    filters += (
        "; on an investor referral row the basis is the client's dealings of all time and the"
        " amount the commissions in the period"
    )
    if not staff.can_view(FINANCE):
        filters += ", withdrawals not shown to this role"
    return await csv_download(
        session,
        staff,
        list_key="broker_statement",
        title=f"Referrals, commissions and settlements of {name} ({u.id})",
        entity_type="user",
        entity_id=str(u.id),
        filters_text=filters,
        header=header,
        rows=rows,
        ip=ip,
    )


async def all_csv(
    session: AsyncSession, staff: Staff, *, sc: Scope | None = None, ip: str | None = None
) -> tuple[bytes, str]:
    """R-12: every broker on one line, as the list counts them."""
    _require_download(staff)
    staff.require(AREA)
    sc = sc or Scope()
    cond = _brokers_cond(sc)
    check_size(int(await session.scalar(select(func.count(User.id)).where(*cond)) or 0))
    users = list(await session.scalars(select(User).where(*cond).order_by(User.created_at)))
    figures = await _figures(session, select(User.id).where(*cond), sc)
    header = [
        "Broker id",
        "Name",
        "Email",
        "Account",
        "Codes",
        "Investor referrals",
        "Invited, not joined",
        "Property referrals",
        "Commissions",
        "Basis (USD)",
        "Accrued (USD)",
        "Approved (USD)",
        "Paid (USD)",
        "Remaining (USD)",
    ]
    rows = []
    for u in users:
        f = figures[u.id]
        p = _person(staff, u) or {}
        rows.append(
            [str(u.id), p.get("name") or "", p.get("email") or "", _account(u),
             " ".join(f["codes"]), f["investors"], f["invited"], f["properties"],
             f["commission_count"], f["basis"], f["commissions"]["accrued"],
             f["commissions"]["approved"], f["commissions"]["paid"], f["remaining"]]
        )  # fmt: skip
    return await csv_download(
        session,
        staff,
        list_key="brokers",
        title="Brokers: referrals and commissions",
        entity_type="user",
        filters_text=sc.text(),
        header=header,
        rows=rows,
        ip=ip,
    )
