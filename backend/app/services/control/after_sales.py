"""After-sales in one place (S-42, R-21; REQ-090 / REQ-091).

One tab per kind of after-sales operation the platform runs: installments and collection,
returns, certificates, unit transfers, balances, gifts, family accounts, beneficiaries and
estate claims. Each kind is counted by its state, in a period, for a party and a property,
and every row opens the record it is about (the party's file, the property's file).

Every kind is read through one shape (``_KINDS``): the record's id and reference, its state,
the date it is counted on, the party, the other party, the property, units and amount. The
date is the one the operation is about: an installment's due date (so "late" is a state of
its own: due before today and still not paid, whether or not the job marked it), a return's
payment, everything else its creation. Balances are a state now, not an operation: the
period does not apply to them.

Test data (DF-02) is left out unless asked for: a test party, or a test listing.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import (
    Date,
    DateTime,
    Integer,
    Numeric,
    Select,
    Text,
    and_,
    case,
    cast,
    func,
    literal,
    null,
    or_,
    select,
)
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models import (
    FamilyGroup,
    FamilyMember,
    FamilyTransfer,
    InvestmentCertificate,
    OwnershipLedger,
    Property,
    Wallet,
)
from app.models.distributions import Distribution, DistributionItem
from app.models.estate import EstateBeneficiary, EstateClaim
from app.models.gifting import ScheduledGift
from app.models.identity import User
from app.models.installments import InstallmentPayment, InstallmentPlan
from app.models.transfers import Transfer
from app.services.control.access import PERSONAL, Staff
from app.services.control.dates import day_after
from app.services.control.export import check_size, csv_download
from app.services.control.investor_file import _iso, _money
from app.services.control.properties import _is_test
from app.services.control.sql import among

AREA = "after_sales"
LIST_MAX = 500
PERIOD_MAX_DAYS = 3660


def _no_id():
    return cast(null(), PG_UUID(as_uuid=True))


def _no_int():
    return cast(null(), Integer)


def _no_num():
    return cast(null(), Numeric(18, 2))


def _no_text():
    return cast(null(), Text)


def _day(col):
    """A calendar date as the UTC midnight it starts (the DB session is not in UTC)."""
    return func.timezone("UTC", cast(col, DateTime))


def _installments() -> Select:
    p, plan = InstallmentPayment, InstallmentPlan
    # late only on a running plan (a plan waiting for its first payment or a review has its
    # schedule moved to the day it starts), and against today in UTC (the session is not UTC)
    today = cast(func.timezone("UTC", func.now()), Date)
    late = and_(plan.status == "active", p.status.in_(("scheduled", "overdue")), p.due_date < today)
    return (
        select(
            p.id.label("id"),
            _no_text().label("ref"),
            case((late, literal("overdue")), else_=p.status).label("state"),
            _day(p.due_date).label("at"),
            plan.investor_id.label("party"),
            _no_id().label("other"),
            plan.property_id.label("property"),
            p.vest_units.label("units"),
            p.total_amount.label("amount"),
        )
        .select_from(p)
        .join(plan, plan.id == p.plan_id)
    )


def _returns() -> Select:
    i, d = DistributionItem, Distribution
    return (
        select(
            i.id.label("id"),
            _no_text().label("ref"),
            d.status.label("state"),
            i.created_at.label("at"),
            i.user_id.label("party"),
            _no_id().label("other"),
            d.property_id.label("property"),
            i.units.label("units"),
            i.net_amount.label("amount"),
        )
        .select_from(i)
        .join(d, d.id == i.distribution_id)
    )


def _certificates() -> Select:
    c = InvestmentCertificate
    return select(
        c.id.label("id"),
        c.number.label("ref"),
        c.status.label("state"),
        c.created_at.label("at"),
        c.user_id.label("party"),
        _no_id().label("other"),
        c.property_id.label("property"),
        c.units.label("units"),
        _no_num().label("amount"),
    )


def _transfers() -> Select:
    t = Transfer
    return select(
        t.id.label("id"),
        t.reference.label("ref"),
        t.status.label("state"),
        t.created_at.label("at"),
        t.sender_id.label("party"),
        t.recipient_id.label("other"),
        t.property_id.label("property"),
        t.units.label("units"),
        t.amount.label("amount"),
    )


def _balances() -> Select:
    w = Wallet
    return select(
        w.id.label("id"),
        _no_text().label("ref"),
        case((w.balance > 0, "positive"), (w.balance < 0, "negative"), else_="zero").label("state"),
        w.updated_at.label("at"),
        w.user_id.label("party"),
        _no_id().label("other"),
        _no_id().label("property"),
        _no_int().label("units"),
        w.balance.label("amount"),
    )


def _gifts() -> Select:
    g = ScheduledGift
    return select(
        g.id.label("id"),
        _no_text().label("ref"),
        g.status.label("state"),
        g.created_at.label("at"),
        g.giver_id.label("party"),
        g.recipient_user_id.label("other"),
        g.property_id.label("property"),
        g.units.label("units"),
        g.amount.label("amount"),
    )


def _family() -> Select:
    t, grp, to = FamilyTransfer, FamilyGroup, FamilyMember
    return (
        select(
            t.id.label("id"),
            _no_text().label("ref"),
            t.status.label("state"),
            t.created_at.label("at"),
            grp.owner_id.label("party"),
            to.user_id.label("other"),
            t.property_id.label("property"),
            t.units.label("units"),
            t.transfer_fee.label("amount"),
        )
        .select_from(t)
        .join(grp, grp.id == t.family_group_id)
        .outerjoin(to, to.id == t.to_member_id)
    )


def _beneficiaries() -> Select:
    b = EstateBeneficiary
    return select(
        b.id.label("id"),
        _no_text().label("ref"),
        b.status.label("state"),
        b.created_at.label("at"),
        b.owner_id.label("party"),
        b.beneficiary_user_id.label("other"),
        _no_id().label("property"),
        _no_int().label("units"),
        _no_num().label("amount"),
    )


def _claims() -> Select:
    c = EstateClaim
    return select(
        c.id.label("id"),
        c.reference.label("ref"),
        c.status.label("state"),
        c.created_at.label("at"),
        c.claimant_user_id.label("party"),
        c.subject_user_id.label("other"),
        _no_id().label("property"),
        _no_int().label("units"),
        _no_num().label("amount"),
    )


@dataclass(frozen=True)
class Kind:
    query: Callable[[], Select]
    title: str
    party: str  # what the party is in this kind
    other: str | None
    amount: str | None  # what the amount is in this kind (None: it has none)
    dated: bool = True


_KINDS: dict[str, Kind] = {
    "installments": Kind(
        _installments, "Installments and collection", "Investor", None, "Amount due"
    ),
    "returns": Kind(_returns, "Returns", "Investor", None, "Net paid"),
    "certificates": Kind(_certificates, "Certificates", "Holder", None, None),
    "transfers": Kind(_transfers, "Unit transfers", "Sender", "Recipient", "Value"),
    "balances": Kind(_balances, "Balances", "Wallet holder", None, "Balance", dated=False),
    "gifts": Kind(_gifts, "Gifts", "Giver", "Recipient", "Amount given"),
    "family": Kind(_family, "Family accounts", "Family owner", "Member", "Transfer fee"),
    "beneficiaries": Kind(_beneficiaries, "Beneficiaries", "Holder", "Beneficiary", None),
    "claims": Kind(_claims, "Claims", "Claimant", "Account holder", None),
}
KINDS = tuple(_KINDS)


def header_of(kind: str) -> list[str]:
    """The columns of a kind's download (the report library offers them to choose from)."""
    k = _KINDS[kind]
    amount = f"{k.amount or 'Amount'} (USD)"
    other = k.other or "Other party"
    return ["Kind", "Record id", "Reference", "State", "Date (UTC)", k.party, other, "Property",
            "Units", amount]  # fmt: skip


@dataclass(frozen=True)
class Filters:
    kind: str = "installments"
    state: str | None = None
    start: dt.date | None = None
    end: dt.date | None = None
    party_id: str | None = None
    property_id: str | None = None
    include_test: bool = False


def _uuid(value: str | None, what: str) -> uuid.UUID | None:
    if not value:
        return None
    try:
        return uuid.UUID(value)
    except ValueError as exc:
        raise AppError("CC_BAD_FILTER", f"No such {what}.", status_code=422) from exc


def _period(f: Filters) -> tuple[dt.datetime | None, dt.datetime | None]:
    if f.start is None and f.end is None:
        return None, None
    if f.start and f.end and (f.start > f.end or (f.end - f.start).days > PERIOD_MAX_DAYS):
        raise AppError("CC_BAD_FILTER", "The period is not valid.", status_code=422)
    lo = dt.datetime.combine(f.start, dt.time.min, dt.UTC) if f.start else None
    hi = day_after(f.end) if f.end else None
    return lo, hi


def _kind(f: Filters) -> Kind:
    k = _KINDS.get(f.kind)
    if k is None:
        raise AppError("CC_BAD_FILTER", "Unknown after-sales kind.", status_code=422)
    return k


def _where(sq, k: Kind, f: Filters) -> list:
    """Every filter but the state (the counts by state read the rest)."""
    cond: list = []
    lo, hi = _period(f)
    if k.dated and lo is not None:
        cond.append(sq.c.at >= lo)
    if k.dated and hi is not None:
        cond.append(sq.c.at < hi)
    party = _uuid(f.party_id, "party")
    if party is not None:
        cond.append(or_(sq.c.party == party, sq.c.other == party))
    prop = _uuid(f.property_id, "property")
    if prop is not None:
        cond.append(sq.c.property == prop)
    if not f.include_test:
        tests = select(User.id).where(User.is_test.is_(True))
        # a record is test data when either person on it is a test account
        cond.append(or_(sq.c.party.is_(None), sq.c.party.not_in(tests)))
        cond.append(or_(sq.c.other.is_(None), sq.c.other.not_in(tests)))
        cond.append(
            or_(
                sq.c.property.is_(None), sq.c.property.not_in(select(Property.id).where(_is_test()))
            )
        )
    return cond


def _person(staff: Staff, u: User | None) -> dict | None:
    if u is None:
        return None
    return {
        "id": str(u.id),
        "name": staff.show(u.full_name, PERSONAL),
        "email": staff.show(u.email, PERSONAL, "email"),
    }


async def _read(
    session: AsyncSession, staff: Staff, f: Filters, *, limit: int | None
) -> dict[str, Any]:
    k = _kind(f)
    sq = k.query().subquery()
    cond = _where(sq, k, f)
    counts = {
        str(s): int(n)
        for s, n in await session.execute(
            select(sq.c.state, func.count()).where(*cond).group_by(sq.c.state)
        )
    }
    if f.state:
        cond.append(sq.c.state == f.state)
    # what needs a person first (an overdue installment), then the newest
    first = case((sq.c.state == "overdue", 0), else_=1)
    q = select(sq).where(*cond).order_by(first, sq.c.at.desc().nulls_last(), sq.c.id)
    rows = (await session.execute(q.limit(limit) if limit else q)).all()
    ids = {r.party for r in rows} | {r.other for r in rows}
    ids.discard(None)
    users = (
        {u.id: u for u in await session.scalars(select(User).where(among(User.id, ids)))}
        if ids
        else {}
    )
    props = {r.property for r in rows if r.property}
    titles = (
        dict(
            (
                await session.execute(
                    select(Property.id, Property.title).where(among(Property.id, props))
                )
            ).all()
        )
        if props
        else {}
    )
    return {
        "kind": f.kind,
        "title": k.title,
        "party_is": k.party,
        "other_is": k.other,
        "amount_is": k.amount,
        "dated": k.dated,
        "state": f.state,
        "counts": counts,
        "total": sum(counts.values()) if not f.state else counts.get(f.state, 0),
        "rows": [
            {
                "id": str(r.id),
                "ref": r.ref,
                "state": r.state,
                "at": _iso(r.at),
                "party": _person(staff, users.get(r.party)),
                "other": _person(staff, users.get(r.other)),
                "property_id": str(r.property) if r.property else None,
                "property": titles.get(r.property),
                "units": r.units,
                "amount": _money(r.amount) if r.amount is not None else None,
            }
            for r in rows
        ],
    }


async def operations(
    session: AsyncSession, staff: Staff, f: Filters, *, limit: int | None = LIST_MAX
) -> dict[str, Any]:
    """S-42: one kind, counted by state, with its rows (newest first)."""
    staff.require(AREA)
    return await _read(session, staff, f, limit=limit)


async def summary(session: AsyncSession, staff: Staff, f: Filters) -> dict[str, Any]:
    """How many of each kind match the period, party, property (the tab counts)."""
    staff.require(AREA)
    out: dict[str, int] = {}
    for key, k in _KINDS.items():
        sq = k.query().subquery()
        g = Filters(
            kind=key, start=f.start, end=f.end, party_id=f.party_id,
            property_id=f.property_id, include_test=f.include_test,
        )  # fmt: skip
        out[key] = int(
            await session.scalar(select(func.count()).select_from(sq).where(*_where(sq, k, g))) or 0
        )
    # the properties a filter can name: every one with a unit held or a plan on it
    some = or_(
        Property.id.in_(select(OwnershipLedger.property_id)),
        Property.id.in_(select(InstallmentPlan.property_id)),
    )
    test = [] if f.include_test else [Property.id.not_in(select(Property.id).where(_is_test()))]
    props = [
        {"id": str(i), "title": t}
        for i, t in await session.execute(
            select(Property.id, Property.title).where(some, *test).order_by(Property.title)
        )
    ]
    party = await session.get(User, _uuid(f.party_id, "party")) if f.party_id else None
    return {"kinds": out, "properties": props, "party": _person(staff, party)}


def _who(p: dict | None) -> str:
    return " · ".join(x for x in ((p or {}).get("name"), (p or {}).get("email")) if x)


async def operations_csv(
    session: AsyncSession, staff: Staff, f: Filters, *, ip: str | None = None
) -> tuple[bytes, str]:
    """R-21: one kind with the filters on the screen, every row (the size guard applies)."""
    staff.require_export(AREA)
    head = await _read(session, staff, f, limit=1)
    check_size(head["total"])
    data = await _read(session, staff, f, limit=None)
    k = _kind(f)
    text = [f"kind={f.kind}"]
    if f.state:
        text.append(f"state={f.state}")
    if k.dated and (f.start or f.end):
        text.append(f"period={f.start or '…'}..{f.end or '…'}")
    if f.party_id:
        text.append(f"party={f.party_id}")
    if f.property_id:
        text.append(f"property={f.property_id}")
    text.append("test data included" if f.include_test else "test data left out")
    return await csv_download(
        session,
        staff,
        list_key="after_sales",
        title=f"After-sales: {k.title}",
        entity_type=f"after_sales_{f.kind}",
        filters_text=", ".join(text),
        header=header_of(f.kind),
        rows=[[k.title, r["id"], r["ref"] or "", r["state"], r["at"] or "", _who(r["party"]),
               _who(r["other"]), r["property"] or r["property_id"] or "",
               r["units"] if r["units"] is not None else "", r["amount"] or ""]
              for r in data["rows"]],
        ip=ip,
    )  # fmt: skip
