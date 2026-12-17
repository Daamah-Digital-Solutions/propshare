"""S-10: the investor list and its four counts (P3-1, K-01 … K-04).

Every count is the length of a list the person can open: the count and its list are built from
the same query with the same filters, so they can never disagree. Each count carries its
definition in words, shown beside it.

The definitions are the data dictionary's (09, sections 3 and 5):

* K-01 registered: open accounts with the investor role that are not staff (every account gets
  the investor role, staff accounts too: the admin and content-editor roles and anyone given a
  Control Center role are left out).
* K-02 verified: of those, identity verified (KYC ``verified``).
* K-03 bought: of those, a purchase from a listing that went through, an installment plan they
  started (``sales_rule``: ``first_investor_id``, kept when the plan changes hands; not a part
  taken from another's plan, ``parent_plan_id``), or units bought with reinvested returns
  (ledger ``reinvest`` / ``family_reinvest``, which have no purchase row).
* K-04 holding: of those, more than zero units of at least one property today (ownership
  ledger), however they came to them.

Test accounts (DF-02) and closed accounts are left out unless asked for. Names and contact are
shown, matched and downloaded as the person's role sees them (``Staff.show``).
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

from sqlalchemy import Select, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.errors import AppError
from app.models import Investment, KycVerification, StaffMember, UserRole
from app.models.base import AppRole, InvestmentStatus, KycStatus
from app.models.broker import BrokerReferral
from app.models.identity import User
from app.models.investments import OwnershipLedger
from app.services.control import sales_rule
from app.services.control.access import PERSONAL, Staff
from app.services.control.export import check_size, csv_download
from app.services.control.sql import among

AREA = "parties"
PAGE_MAX = 200
OFFSET_MAX = 10_000

_BOUGHT = (InvestmentStatus.confirmed, InvestmentStatus.active, InvestmentStatus.completed)
_REINVEST = ("reinvest", "family_reinvest")
_STAFF_ROLES = (AppRole.admin, AppRole.content_editor)
_CHUNK = 10_000  # ids per IN (...): the driver takes at most 32,767 parameters

# segment -> (count key, label, definition)
SEGMENTS: dict[str, tuple[str, str, str]] = {
    "registered": (
        "K-01",
        "Registered investors",
        "Open accounts with the investor role, staff accounts left out.",
    ),
    "verified": (
        "K-02",
        "Verified investors",
        "Registered investors whose identity check is verified.",
    ),
    "bought": (
        "K-03",
        "Investors who bought",
        "Registered investors who bought from a listing: at least one purchase that went"
        " through (confirmed, active or completed), an installment plan they started (active or"
        " completed), even if it is held by someone else now, or units bought with reinvested"
        " returns. Units bought on the secondary market, a plan or part of a plan taken over,"
        " and units received are not counted here.",
    ),
    "holding": (
        "K-04",
        "Investors holding units",
        "Registered investors who hold more than zero units of at least one property today,"
        " however they came to them (a purchase, a resale, a gift, a transfer or an estate).",
    ),
}
KYC_FILTERS = ("verified", "submitted", "rejected", "pending", "none")
# as the screen words them (Investors.tsx), so the file reads the same
KYC_LABEL = {
    "verified": "Verified",
    "submitted": "Submitted",
    "rejected": "Rejected",
    "pending": "Not started",
    "none": "No check",
}
SOURCE_LABEL = {"email": "Email", "google": "Google", "apple": "Apple", "staff": "Opened by staff"}


def _is_investor():
    """The investor role, and not staff (data dictionary, section 3)."""
    return (
        exists().where(UserRole.user_id == User.id, UserRole.role == AppRole.investor)
        & ~exists().where(UserRole.user_id == User.id, UserRole.role.in_(_STAFF_ROLES))
        & ~exists().where(StaffMember.user_id == User.id)
    )


def _verified():
    return exists().where(
        KycVerification.user_id == User.id, KycVerification.status == KycStatus.verified
    )


def _bought():
    return or_(
        exists().where(Investment.user_id == User.id, Investment.status.in_(_BOUGHT)),
        exists().where(sales_rule.own_plan(User.id)),
        exists().where(OwnershipLedger.user_id == User.id, OwnershipLedger.reason.in_(_REINVEST)),
    )


def _holding():
    held = (
        select(OwnershipLedger.property_id)
        .where(OwnershipLedger.user_id == User.id)
        .group_by(OwnershipLedger.property_id)
        .having(func.sum(OwnershipLedger.units) > 0)
    )
    return exists(held)


_SEGMENT_COND = {"verified": _verified, "bought": _bought, "holding": _holding}


def _base(
    staff: Staff,
    *,
    country: str | None = None,
    kyc: str | None = None,
    source: str | None = None,
    broker: str | None = None,
    q: str | None = None,
    include_test: bool = False,
    include_closed: bool = False,
) -> Select:
    """Registered investors (K-01) narrowed by the filters; every count starts here."""
    stmt = select(User).where(_is_investor())
    if not include_test:
        stmt = stmt.where(User.is_test.is_(False))
    if not include_closed:
        stmt = stmt.where(User.closed_at.is_(None))
    if country:
        code = country.strip().upper()
        stmt = stmt.where(
            User.country_of_residence.is_(None)
            if code == "NONE"
            else User.country_of_residence == code
        )
    if source:
        stmt = stmt.where(
            User.signup_source.is_(None) if source == "none" else User.signup_source == source
        )
    if kyc:
        if kyc not in KYC_FILTERS:
            raise AppError("CC_BAD_FILTER", f"Unknown verification state: {kyc}.", status_code=422)
        status = select(KycVerification.status).where(KycVerification.user_id == User.id)
        stmt = stmt.where(
            ~exists(status) if kyc == "none" else status.scalar_subquery() == KycStatus(kyc)
        )
    if broker:
        try:
            bid = uuid.UUID(broker)
        except ValueError as exc:
            raise AppError("CC_BAD_FILTER", "Unknown broker.", status_code=422) from exc
        stmt = stmt.where(
            exists().where(BrokerReferral.client_id == User.id, BrokerReferral.broker_id == bid)
        )
    if q:
        text = " ".join(q.split())[:100]
        try:
            stmt = stmt.where(User.id == uuid.UUID(text))
        except ValueError:
            if PERSONAL not in staff.sees:  # a hit would confirm a hidden person: id only
                raise AppError(
                    "CC_BAD_FILTER",
                    "Your role finds an investor by account id only.",
                    status_code=422,
                ) from None
            stmt = stmt.where(
                or_(
                    User.email.icontains(text, autoescape=True),
                    User.full_name.icontains(text, autoescape=True),
                    User.phone.icontains(text, autoescape=True),
                )
            )
    return stmt


def _segment(stmt: Select, segment: str) -> Select:
    if segment not in SEGMENTS:
        raise AppError("CC_BAD_FILTER", f"Unknown list: {segment}.", status_code=422)
    cond = _SEGMENT_COND.get(segment)
    return stmt.where(cond()) if cond else stmt


def _filters_text(segment: str | None, filters: dict[str, Any]) -> str:
    parts = [f"list={segment}"] if segment else []
    parts += [f"{k}={v}" for k, v in filters.items() if v not in (None, "", False)]
    return "; ".join(parts) or "none"


async def counts(session: AsyncSession, staff: Staff, **filters: Any) -> dict[str, Any]:
    """K-01 … K-04 under the filters, each with its definition and the list it opens."""
    staff.require(AREA)
    out = []
    for segment, (key, label, definition) in SEGMENTS.items():
        # the very query the list runs, counted
        stmt = _segment(_base(staff, **filters), segment).with_only_columns(func.count(User.id))
        out.append(
            {
                "key": key,
                "segment": segment,
                "label": label,
                "definition": definition,
                "value": int(await session.scalar(stmt) or 0),
            }
        )
    return {
        "counts": out,
        "test_excluded": not filters.get("include_test", False),
        "closed_excluded": not filters.get("include_closed", False),
    }


async def _kyc_of(session: AsyncSession, ids: list[uuid.UUID]) -> dict[uuid.UUID, str]:
    if not ids:
        return {}
    rows = await session.execute(
        select(KycVerification.user_id, KycVerification.status).where(
            among(KycVerification.user_id, ids)
        )
    )
    return {uid: str(st) for uid, st in rows.all()}


async def _flags(
    session: AsyncSession, ids: list[uuid.UUID]
) -> tuple[set[uuid.UUID], set[uuid.UUID]]:
    if not ids:
        return set(), set()
    bought = set(await session.scalars(select(User.id).where(among(User.id, ids), _bought())))
    holding = set(await session.scalars(select(User.id).where(among(User.id, ids), _holding())))
    return bought, holding


async def _brokers(
    session: AsyncSession, ids: list[uuid.UUID]
) -> dict[uuid.UUID, tuple[uuid.UUID, str | None, str]]:
    if not ids:
        return {}
    b = aliased(User)
    rows = await session.execute(
        select(BrokerReferral.client_id, b.id, b.full_name, b.email)
        .join(b, b.id == BrokerReferral.broker_id)
        .where(among(BrokerReferral.client_id, ids))
    )
    return {cid: (bid, name, email) for cid, bid, name, email in rows.all()}


def _person(staff: Staff, name: str | None, email: str | None) -> dict[str, Any]:
    return {
        "name": staff.show(name, PERSONAL),
        "email": staff.show(email, PERSONAL, "email"),
    }


async def _rows(session: AsyncSession, staff: Staff, users: list[User]) -> list[dict[str, Any]]:
    kyc: dict[uuid.UUID, str] = {}
    bought: set[uuid.UUID] = set()
    holding: set[uuid.UUID] = set()
    brokers: dict[uuid.UUID, tuple[uuid.UUID, str | None, str]] = {}
    for start in range(0, len(users), _CHUNK):  # a long download: in parts the driver takes
        ids = [u.id for u in users[start : start + _CHUNK]]
        kyc |= await _kyc_of(session, ids)
        b, h = await _flags(session, ids)
        bought |= b
        holding |= h
        brokers |= await _brokers(session, ids)
    out = []
    for u in users:
        br = brokers.get(u.id)
        out.append(
            {
                "id": str(u.id),
                **_person(staff, u.full_name, u.email),
                "phone": staff.show(u.phone, PERSONAL, "phone"),
                "country": u.country_of_residence,
                "kyc": kyc.get(u.id, "none"),
                "source": u.signup_source,
                "broker": None
                if br is None
                else {"id": str(br[0]), **_person(staff, br[1], br[2])},
                "joined_at": u.created_at.isoformat() if u.created_at else None,
                "closed": u.closed_at is not None,
                "test": u.is_test,
                "bought": u.id in bought,
                "holding": u.id in holding,
            }
        )
    return out


async def investors(
    session: AsyncSession,
    staff: Staff,
    *,
    segment: str = "registered",
    limit: int = 50,
    offset: int = 0,
    **filters: Any,
) -> dict[str, Any]:
    """One page of the list a count opens, newest account first."""
    staff.require(AREA)
    stmt = _segment(_base(staff, **filters), segment)
    total = int(await session.scalar(stmt.with_only_columns(func.count(User.id))) or 0)
    page = list(
        await session.scalars(
            stmt.order_by(User.created_at.desc(), User.id.desc())
            .limit(min(max(limit, 1), PAGE_MAX))
            .offset(min(max(offset, 0), OFFSET_MAX))
        )
    )
    key, label, definition = SEGMENTS[segment]
    return {
        "segment": segment,
        "key": key,
        "label": label,
        "definition": definition,
        "total": total,
        "rows": await _rows(session, staff, page),
    }


async def facets(session: AsyncSession, staff: Staff) -> dict[str, Any]:
    """What the filters offer: countries and sources in use, and the brokers with clients."""
    staff.require(AREA)
    investor = _is_investor() & User.is_test.is_(False) & User.closed_at.is_(None)
    countries = await session.scalars(
        select(User.country_of_residence)
        .where(investor, User.country_of_residence.is_not(None))
        .distinct()
        .order_by(User.country_of_residence)
    )
    sources = await session.scalars(
        select(User.signup_source)
        .where(investor, User.signup_source.is_not(None))
        .distinct()
        .order_by(User.signup_source)
    )
    rows = await session.execute(
        select(User.id, User.full_name, User.email)
        .where(exists().where(BrokerReferral.broker_id == User.id), User.is_test.is_(False))
        .order_by(User.email)
    )
    return {
        "countries": list(countries),
        "sources": list(sources),
        "brokers": [{"id": str(i), **_person(staff, n, e)} for i, n, e in rows.all()],
        "kyc": list(KYC_FILTERS),
    }


async def export_csv(
    session: AsyncSession,
    staff: Staff,
    *,
    segment: str = "registered",
    ip: str | None = None,
    **filters: Any,
) -> tuple[bytes, str]:
    """The list a count opens, as on screen, with its definition and filters on top."""
    staff.require_export(AREA)
    stmt = _segment(_base(staff, **filters), segment)
    check_size(int(await session.scalar(stmt.with_only_columns(func.count(User.id))) or 0))
    users = list(await session.scalars(stmt.order_by(User.created_at.desc(), User.id.desc())))
    rows = await _rows(session, staff, users)
    key, label, definition = SEGMENTS[segment]

    def yes(v: bool) -> str:
        return "yes" if v else "no"

    return await csv_download(
        session,
        staff,
        list_key="investors",
        title=f"{label} ({key}): {definition}",
        entity_type="user",
        filters_text=_filters_text(segment, filters),
        header=[
            "Account id",
            "Name",
            "Email",
            "Phone",
            "Country of residence",
            "Identity check",
            "Signed up through",
            "Broker",
            "Joined (UTC)",
            "Closed",
            "Test",
            "Bought",
            "Holding",
        ],
        rows=(
            [
                r["id"],
                r["name"] or "",
                r["email"] or "",
                r["phone"] or "",
                r["country"] or "",
                KYC_LABEL.get(r["kyc"], r["kyc"]),
                SOURCE_LABEL.get(r["source"] or "", r["source"] or ""),
                _broker_text(r["broker"]),
                _utc(r["joined_at"]),
                yes(r["closed"]),
                yes(r["test"]),
                yes(r["bought"]),
                yes(r["holding"]),
            ]
            for r in rows
        ),
        ip=ip,
    )


def _utc(iso: str | None) -> str:
    if not iso:
        return ""
    return dt.datetime.fromisoformat(iso).astimezone(dt.UTC).strftime("%Y-%m-%d %H:%M:%S")


def _broker_text(broker: dict[str, Any] | None) -> str:
    if not broker:
        return ""
    who = " · ".join(x for x in (broker.get("name"), broker.get("email")) if x)
    return f"{who} ({broker['id'][:8]})" if who else broker["id"]
