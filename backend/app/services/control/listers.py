"""S-21 / S-22 / S-23: developers, property owners and their listing submissions (P3-6).

* developers     every saved developer with its projects and listings, and a developer's file:
                 its projects with the listings under each, the units offered, sold and left,
                 the different investors, sales and what was collected, and the documents of
                 its listings
* owners         everyone who lists or can list property (the owner role, or a listing they
                 created), and an owner's file: what they submitted and where each stands,
                 what is published, its value and units, and the documents they uploaded
* submissions    owner submissions by state (the same states as the admin desk's)

Sales follow the property cards' rule (``property_service.attach_live_investors``): a purchase
that went through, or an installment plan started. Sales = the purchase amounts (fees apart)
plus the plans' price; collected = those purchases plus the plan installments paid (principal).

Owner dues and settlements (REQ-053) are shown only "where the platform manages them": no
payment to owners exists on PropShare today, and the client is deciding (Q-07); the files say
so rather than show a zero. Test listings (DF-02) are left out of every figure.
"""

from __future__ import annotations

import datetime as dt
import decimal
import uuid
from typing import Any

from sqlalchemy import and_, exists, func, not_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.errors import AppError
from app.models import (
    Document,
    Investment,
    KycVerification,
    OwnershipLedger,
    Property,
    Transaction,
    UserRole,
)
from app.models.base import InvestmentStatus, PropertyStatus
from app.models.compliance import AuditLog
from app.models.developers import Project, SavedDeveloper
from app.models.identity import User
from app.models.installments import InstallmentPayment, InstallmentPlan
from app.services import property_service
from app.services.control import sales_rule
from app.services.control.access import PERSONAL, Staff
from app.services.control.dates import day_after, day_start
from app.services.control.export import check_size, csv_download
from app.services.control.properties import _is_test, _listed, _rows, is_test_listing
from app.services.control.sql import among

AREA = "properties"
LIST_MAX = 500
_BOUGHT = (InvestmentStatus.confirmed, InvestmentStatus.active, InvestmentStatus.completed)
_PLAN_STARTED = ("active", "completed")
_PUBLISHED = (PropertyStatus.active, PropertyStatus.funded, PropertyStatus.closed)
_CENT = decimal.Decimal("0.01")
_ZERO = decimal.Decimal("0")
SETTLEMENTS_NOTE = (
    "Payments to owners and developers are not made through PropShare today, so there are no "
    "dues or settlements to show. This part is built once the client confirms the platform "
    "manages them."
)


def _money(v: decimal.Decimal | None) -> str:
    return str(decimal.Decimal(v or 0).quantize(_CENT))


def _iso(v: Any) -> str | None:
    return v.isoformat() if v is not None else None


def _live():
    """A listing the property list counts: not a test listing (DF-02), and an owner's only once
    approved and not declined (``properties._listed``)."""
    return and_(_listed(), ~_is_test())


# the developer profile fields the file shows (the profile the listing editor saves)
DEVELOPER_FIELDS = (
    "rating",
    "yearsExperience",
    "projectsCompleted",
    "verified",
    "website",
    "about",
)


def _uuid(value: str, what: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError as exc:
        raise AppError("CC_NOT_FOUND", f"No such {what}.", status_code=404) from exc


def _payer(payment_id: Any, holder: Any) -> Any:
    """Who paid an installment, as money collected (K-13) reads it: its wallet entry, else
    the units it vested, else the plan's holder."""

    def first(model: Any) -> Any:
        return (
            select(model.user_id)
            .where(model.source_type == "installment_payment", model.source_id == payment_id)
            .order_by(model.created_at)
            .limit(1)
            .scalar_subquery()
        )

    return func.coalesce(first(Transaction), first(OwnershipLedger), holder)


def _real(uid_col: Any) -> Any:
    """Not a test account: the sales rule leaves them out, as the dashboard does (K-12)."""
    return not_(exists().where(User.id == uid_col, User.is_test.is_(True)))


async def _sales(session: AsyncSession, prop_ids: list[uuid.UUID]) -> dict[str, Any]:
    """Units sold, different investors, and sales and collected per currency (never added
    across currencies) over these listings, by ``sales_rule``: the purchases that went through
    and the plans started, at their full price, a part taken out of a plan counted with its
    plan and bought by the person who started that plan. Collected: those purchases and the
    installments' principal as paid."""
    if not prop_ids:
        return {"units_sold": 0, "investors": 0, "sales": [], "collected": []}
    started = and_(
        among(InstallmentPlan.property_id, prop_ids), InstallmentPlan.status.in_(_PLAN_STARTED)
    )
    bought = (
        select(
            Investment.user_id.label("uid"),
            Investment.units.label("units"),
            Investment.amount.label("amount"),
            Investment.amount.label("cash"),
            Property.currency.label("cur"),
        )
        .join(Property, Property.id == Investment.property_id)
        .where(
            among(Investment.property_id, prop_ids),
            Investment.status.in_(_BOUGHT),
            _real(Investment.user_id),
        )
    )
    paid_base = (
        select(func.coalesce(func.sum(InstallmentPayment.base_amount), 0))
        .where(
            InstallmentPayment.plan_id == InstallmentPlan.id, InstallmentPayment.status == "paid"
        )
        .scalar_subquery()
    )
    fam = sales_rule.plan_family()
    root = aliased(InstallmentPlan)
    planned = (
        select(
            root.first_investor_id.label("uid"),
            InstallmentPlan.units_total.label("units"),
            (InstallmentPlan.unit_price * InstallmentPlan.units_total).label("amount"),
            paid_base.label("cash"),
            Property.currency.label("cur"),
        )
        .select_from(InstallmentPlan)
        .join(fam, fam.c.id == InstallmentPlan.id)
        .join(root, root.id == fam.c.root)
        .join(Property, Property.id == InstallmentPlan.property_id)
        .where(started, _real(root.first_investor_id))
    )
    both = bought.union_all(planned).subquery()
    units, people = (
        await session.execute(
            select(func.coalesce(func.sum(both.c.units), 0), func.count(func.distinct(both.c.uid)))
        )
    ).one()
    per = (
        await session.execute(
            select(both.c.cur, func.sum(both.c.amount), func.sum(both.c.cash))
            .group_by(both.c.cur)
            .order_by(both.c.cur)
        )
    ).all()
    return {
        "units_sold": int(units or 0),
        "investors": int(people or 0),
        "sales": [{"currency": c, "value": _money(s)} for c, s, _x in per],
        "collected": [{"currency": c, "value": _money(x)} for c, _s, x in per],
    }


def _published(r: dict[str, Any]) -> bool:
    """Published, not test, and not a declined submission (``_rows`` keeps ``declined``)."""
    return not r["test"] and r["status"] in ("active", "funded", "closed") and not r.get("declined")


def _units(rows: list[dict[str, Any]]) -> dict[str, int]:
    live = [r for r in rows if _published(r)]
    return {
        "units_offered": sum(r["total_units"] for r in live),
        # only an active listing still sells: a closed one's leftover units are not for sale
        "units_for_sale": sum(r["available_units"] for r in live if r["status"] == "active"),
    }


def _offered(rows: list[dict[str, Any]]) -> list[dict[str, str]]:
    """The value of the published listings, per currency (never added across currencies)."""
    out: dict[str, decimal.Decimal] = {}
    for r in rows:
        if _published(r):
            out[r["currency"]] = out.get(r["currency"], _ZERO) + decimal.Decimal(r["total_value"])
    return [{"currency": c, "value": _money(v)} for c, v in sorted(out.items())]


def _doc(d: Document) -> dict[str, Any]:
    return {
        "id": str(d.id),
        "property_id": str(d.property_id) if d.property_id else None,
        "type": d.type,
        "title": d.title,
        "issuer": d.issuer,
        "issued_on": _iso(d.issued_on),
        "added_at": _iso(d.created_at),
    }


# --------------------------------------------------------------------------- developers
async def developers(session: AsyncSession, staff: Staff) -> dict[str, Any]:
    staff.require(AREA)
    per = (
        select(
            Property.developer_id.label("dev"),
            func.count(Property.id).label("listings"),
            func.count(Property.id).filter(Property.status.in_(_PUBLISHED)).label("published"),
        )
        .where(_live(), Property.developer_id.is_not(None))
        .group_by(Property.developer_id)
        .subquery()
    )
    projects = (
        select(Project.developer_id.label("dev"), func.count(Project.id).label("n"))
        .group_by(Project.developer_id)
        .subquery()
    )
    rows = (
        await session.execute(
            select(SavedDeveloper, per.c.listings, per.c.published, projects.c.n)
            .outerjoin(per, per.c.dev == SavedDeveloper.id)
            .outerjoin(projects, projects.c.dev == SavedDeveloper.id)
            .order_by(SavedDeveloper.name)
        )
    ).all()
    return {
        "total": len(rows),
        "rows": [
            {
                "id": str(d.id),
                "name": d.name,
                "projects": int(n or 0),
                "listings": int(listings or 0),
                "published": int(published or 0),
                "updated_at": _iso(d.updated_at),
            }
            for d, listings, published, n in rows
        ],
    }


async def developer(session: AsyncSession, staff: Staff, developer_id: str) -> dict[str, Any]:
    staff.require(AREA)
    d = await session.get(SavedDeveloper, _uuid(developer_id, "developer"))
    if d is None:
        raise AppError("CC_NOT_FOUND", "No such developer.", status_code=404)
    props = list(
        await session.scalars(
            select(Property)
            .where(Property.developer_id == d.id, _listed())
            .order_by(Property.created_at.desc(), Property.id.desc())
            .limit(LIST_MAX)
        )
    )
    rows = await _rows(session, props)
    projects = list(
        await session.scalars(
            select(Project).where(Project.developer_id == d.id).order_by(Project.name)
        )
    )
    live_ids = [uuid.UUID(r["id"]) for r in rows if not r["test"]]
    docs = (
        list(
            await session.scalars(
                select(Document)
                .where(
                    among(Document.property_id, [p.id for p in props]), Document.user_id.is_(None)
                )
                .order_by(Document.created_at.desc())
                .limit(LIST_MAX)
            )
        )
        if props
        else []
    )
    raw = d.profile if isinstance(d.profile, dict) else {}
    profile: dict[str, str] = {}
    for k in DEVELOPER_FIELDS:
        v = raw.get(k)
        if v in (None, "") or isinstance(v, (dict, list)):
            continue
        if isinstance(v, bool):
            profile[k] = "yes" if v else "no"
        elif k == "website" and not str(v).lower().startswith(("http://", "https://")):
            continue  # shown as a link: only a web address
        else:
            profile[k] = str(v)
    return {
        "id": str(d.id),
        "name": d.name,
        "slug": d.slug,
        "profile": profile,
        "created_at": _iso(d.created_at),
        "updated_at": _iso(d.updated_at),
        "figures": {**_units(rows), **(await _sales(session, live_ids))},
        "offered": _offered(rows),
        "projects": [
            {
                "id": str(p.id),
                "name": p.name,
                "stage": p.stage,
                "currency": p.currency,
                "value": None if p.value is None else _money(p.value),
                "listings": [r for r in rows if r["project"] and r["project"]["id"] == str(p.id)],
            }
            for p in projects
        ],
        "without_project": [r for r in rows if r["project"] is None],
        "documents": [_doc(x) for x in docs],
        "settlements": {"managed": False, "note": SETTLEMENTS_NOTE},
    }


# --------------------------------------------------------------------------- owners
def _owner_ids():
    return or_(
        User.id.in_(select(UserRole.user_id).where(UserRole.role == "owner")),
        User.id.in_(select(Property.owner_id).where(Property.owner_id.is_not(None))),
    )


def submission_state(p: Property) -> str:
    """Where an owner's listing stands, by the admin desk's rules (``admin_owner``)."""
    status = p.status.value if hasattr(p.status, "value") else str(p.status)
    if status == "under_review":
        return "waiting_review"
    if status == "draft":
        if p.review_outcome == "changes_requested":
            return "changes_requested"
        return "not_submitted" if p.submitted_at is None else "draft"
    if status in ("active", "funded"):
        return "listed" if status == "active" else "listed_funded"
    return "declined" if p.review_outcome == "declined" else "closed"


async def owners(
    session: AsyncSession, staff: Staff, *, include_test: bool = False
) -> dict[str, Any]:
    """The property owners; test accounts (DF-02) left out unless asked for."""
    staff.require(AREA)
    cond = [_owner_ids()] + ([] if include_test else [User.is_test.is_(False)])
    total = int(await session.scalar(select(func.count(User.id)).where(*cond)) or 0)
    users = list(
        await session.scalars(
            select(User).where(*cond).order_by(User.created_at.desc()).limit(LIST_MAX)
        )
    )
    ids = [u.id for u in users]
    counts: dict[uuid.UUID, dict[str, int]] = {}
    if ids:
        for owner_id, status, declined, n in (
            await session.execute(
                select(
                    Property.owner_id,
                    Property.status,
                    func.coalesce(Property.review_outcome, "") == "declined",
                    func.count(Property.id),
                )
                .where(among(Property.owner_id, ids))
                .group_by(Property.owner_id, Property.status, Property.review_outcome)
            )
        ).all():
            c = counts.setdefault(owner_id, {"submitted": 0, "waiting": 0, "published": 0})
            c["submitted"] += int(n)
            # as the admin desk counts them: waiting = under review; published = approved
            if status == PropertyStatus.under_review:
                c["waiting"] += int(n)
            if status in _PUBLISHED and not declined:
                c["published"] += int(n)
    return {
        "total": total,
        "rows": [
            {
                "id": str(u.id),
                "name": staff.show(u.full_name, PERSONAL),
                "email": staff.show(u.email, PERSONAL, "email"),
                **counts.get(u.id, {"submitted": 0, "waiting": 0, "published": 0}),
                "joined_at": _iso(u.created_at),
            }
            for u in users
        ],
    }


async def owner(session: AsyncSession, staff: Staff, owner_id: str) -> dict[str, Any]:
    staff.require(AREA)
    uid = _uuid(owner_id, "owner")
    u = await session.scalar(select(User).where(User.id == uid, _owner_ids()))
    if u is None:
        raise AppError("CC_NOT_FOUND", "No such owner.", status_code=404)
    props = list(
        await session.scalars(
            select(Property)
            .where(Property.owner_id == u.id)
            .order_by(func.coalesce(Property.submitted_at, Property.created_at).desc())
            .limit(LIST_MAX)
        )
    )
    rows = await _rows(session, props)
    by_id = {p.id: p for p in props}
    for r in rows:
        p = by_id[uuid.UUID(r["id"])]
        r["state"] = submission_state(p)
        r["declined"] = r["state"] == "declined"
        r["submitted_at"] = _iso(p.submitted_at)
        r["reviewed_at"] = _iso(p.reviewed_at)
    kyc = await session.scalar(select(KycVerification).where(KycVerification.user_id == u.id))
    docs = (
        list(
            await session.scalars(
                select(Document)
                .where(among(Document.property_id, [p.id for p in props]))
                .order_by(Document.created_at.desc())
                .limit(LIST_MAX)
            )
        )
        if props
        else []
    )
    live_ids = [uuid.UUID(r["id"]) for r in rows if not r["test"] and not r["declined"]]
    return {
        "id": str(u.id),
        "name": staff.show(u.full_name, PERSONAL),
        "email": staff.show(u.email, PERSONAL, "email"),
        "phone": staff.show(u.phone, PERSONAL, "phone") if u.phone else None,
        "kyc": None if kyc is None else str(getattr(kyc.status, "value", kyc.status)),
        "joined_at": _iso(u.created_at),
        "figures": {**_units(rows), **(await _sales(session, live_ids))},
        "offered": _offered(rows),
        "listings": rows,
        "documents": [_doc(x) for x in docs],
        "settlements": {"managed": False, "note": SETTLEMENTS_NOTE},
    }


# --------------------------------------------------------------------------- submissions
SUBMISSION_SHOW: dict[str, Any] = {
    "review": lambda: Property.status == PropertyStatus.under_review,
    "changes": lambda: and_(
        Property.status == PropertyStatus.draft, Property.review_outcome == "changes_requested"
    ),
    "drafts": lambda: and_(
        Property.status == PropertyStatus.draft, Property.submitted_at.is_(None)
    ),
    "decided": lambda: Property.status.in_(_PUBLISHED),
    "all": lambda: Property.id.is_not(None),
}


async def submissions(session: AsyncSession, staff: Staff, show: str = "review") -> dict[str, Any]:
    staff.require(AREA)
    if show not in SUBMISSION_SHOW:
        raise AppError("CC_BAD_FILTER", f"Unknown list: {show}.", status_code=422)
    mine = Property.owner_id.is_not(None)
    counts = {
        key: int(await session.scalar(select(func.count(Property.id)).where(mine, cond())) or 0)
        for key, cond in SUBMISSION_SHOW.items()
    }
    props = list(
        await session.scalars(
            select(Property)
            .where(mine, SUBMISSION_SHOW[show]())
            .order_by(func.coalesce(Property.submitted_at, Property.created_at).desc())
            .limit(LIST_MAX)
        )
    )
    owners_ = (
        {
            x.id: x
            for x in await session.scalars(
                select(User).where(among(User.id, {p.owner_id for p in props}))
            )
        }
        if props
        else {}
    )
    return {
        "show": show,
        "counts": counts,
        "rows": [
            {
                "id": str(p.id),
                "title": p.title,
                "location": p.location,
                "state": submission_state(p),
                "owner": {
                    "id": str(p.owner_id),
                    "name": staff.show(owners_[p.owner_id].full_name, PERSONAL)
                    if p.owner_id in owners_
                    else None,
                    "email": staff.show(owners_[p.owner_id].email, PERSONAL, "email")
                    if p.owner_id in owners_
                    else None,
                },
                "submitted_at": _iso(p.submitted_at),
                "reviewed_at": _iso(p.reviewed_at),
                "created_at": _iso(p.created_at),
                "test": is_test_listing(p),
            }
            for p in props
        ],
    }


# --------------------------------------------------------------------------- R-10
async def _sales_by_listing(
    session: AsyncSession,
    prop_ids: list[uuid.UUID],
    lo: dt.datetime | None,
    hi: dt.datetime | None,
) -> dict[uuid.UUID, tuple[int, int, decimal.Decimal, decimal.Decimal]]:
    """Per listing, in the period: units sold, different investors and sales (the purchases
    that went through and the plan families started in it, ``sales_rule``), and collected: the
    purchases that went through in it and the installments' principal paid in it, whatever
    month their plan started. In the listing's own currency."""
    if not prop_ids:
        return {}

    def within(col):
        return and_(
            col >= lo if lo is not None else True,
            col < hi if hi is not None else True,
        )

    bought = select(
        Investment.property_id.label("pid"),
        Investment.user_id.label("uid"),
        Investment.units.label("units"),
        Investment.amount.label("amount"),
    ).where(
        among(Investment.property_id, prop_ids),
        Investment.status.in_(_BOUGHT),
        within(sales_rule.sold_at()),
        _real(Investment.user_id),
    )
    fams = sales_rule.family_sales(props=prop_ids, lo=lo, hi=hi).subquery()
    planned = select(fams.c.pid, fams.c.uid, fams.c.units, fams.c.amount).where(_real(fams.c.uid))
    both = bought.union_all(planned).subquery()
    out: dict[uuid.UUID, list] = {}
    for pid, u, n, amount in (
        await session.execute(
            select(
                both.c.pid,
                func.coalesce(func.sum(both.c.units), 0),
                func.count(func.distinct(both.c.uid)),
                func.coalesce(func.sum(both.c.amount), 0),
            ).group_by(both.c.pid)
        )
    ).all():
        out[pid] = [int(u), int(n), decimal.Decimal(amount), _ZERO]

    cash_bought = select(
        Investment.property_id.label("pid"), Investment.amount.label("cash")
    ).where(
        among(Investment.property_id, prop_ids),
        Investment.status.in_(_BOUGHT),
        within(sales_rule.sold_at()),
        _real(Investment.user_id),
    )
    cash_paid = (
        select(
            InstallmentPlan.property_id.label("pid"),
            InstallmentPayment.base_amount.label("cash"),
        )
        .join(InstallmentPlan, InstallmentPlan.id == InstallmentPayment.plan_id)
        .where(
            among(InstallmentPlan.property_id, prop_ids),
            InstallmentPlan.status.in_(_PLAN_STARTED),
            InstallmentPayment.status == "paid",
            _real(_payer(InstallmentPayment.id, InstallmentPlan.investor_id)),
            within(func.coalesce(InstallmentPayment.paid_at, InstallmentPayment.created_at)),
        )
    )
    cash = cash_bought.union_all(cash_paid).subquery()
    for pid, received in (
        await session.execute(
            select(cash.c.pid, func.coalesce(func.sum(cash.c.cash), 0)).group_by(cash.c.pid)
        )
    ).all():
        row = out.setdefault(pid, [0, 0, _ZERO, _ZERO])
        row[3] = max(decimal.Decimal(received), _ZERO)
    return {pid: (u, n, s_, c) for pid, (u, n, s_, c) in out.items()}


async def sales_csv(
    session: AsyncSession,
    staff: Staff,
    *,
    developer_id: str | None = None,
    owner_id: str | None = None,
    start: dt.date | None = None,
    end: dt.date | None = None,
    ip: str | None = None,
) -> tuple[bytes, str]:
    """R-10: one line per listing of a developer or an owner (test listings left out): its
    project, units offered, sold in the period and still for sale, the different investors,
    and sales and collected in the period, in the listing's currency."""
    staff.require_export(AREA)
    if start and end and (start > end or (end - start).days > 3660):
        raise AppError("CC_BAD_FILTER", "The period is not valid.", status_code=422)
    which = [or_(Property.developer_id.is_not(None), Property.owner_id.is_not(None))]
    if developer_id:
        which.append(Property.developer_id == _uuid(developer_id, "developer"))
    if owner_id:
        which.append(Property.owner_id == _uuid(owner_id, "owner"))
    count = int(await session.scalar(select(func.count(Property.id)).where(_live(), *which)) or 0)
    check_size(count)
    props = list(
        await session.scalars(
            select(Property).where(_live(), *which).order_by(Property.title, Property.id)
        )
    )
    rows = await _rows(session, props)
    lo = day_start(start) if start else None
    hi = day_after(end) if end else None
    sold = await _sales_by_listing(session, [p.id for p in props], lo, hi)
    owners = {
        u.id: u
        for u in await session.scalars(
            select(User).where(among(User.id, list({p.owner_id for p in props if p.owner_id})))
        )
    } if any(p.owner_id for p in props) else {}  # fmt: skip
    lines = []
    for p, r in zip(props, rows, strict=True):
        units, people, sales, cash = sold.get(p.id, (0, 0, _ZERO, _ZERO))
        o = owners.get(p.owner_id) if p.owner_id else None
        lines.append(
            [
                (r["developer"] or {}).get("name") or "",
                staff.show(o.full_name, PERSONAL) if o else "",
                staff.show(o.email, PERSONAL, "email") if o else "",
                (r["project"] or {}).get("name") or "",
                r["title"],
                r["status"],
                r["currency"],
                r["total_units"] if _published(r) else 0,
                units,
                r["available_units"] if _published(r) and r["status"] == "active" else 0,
                people,
                _money(sales),
                _money(cash),
            ]
        )
    words = [
        f"period {start or 'start'} to {end or 'today'}",
        *([f"developer = {developer_id}"] if developer_id else []),
        *([f"owner = {owner_id}"] if owner_id else []),
        "test listings left out",
    ]
    return await csv_download(
        session,
        staff,
        list_key="lister_sales",
        title="Developer and owner sales (R-10)",
        entity_type="cc_list",
        filters_text="; ".join(words),
        header=[
            "Developer",
            "Owner",
            "Owner email",
            "Project",
            "Listing",
            "Listing state",
            "Currency",
            "Units offered",
            "Units sold in the period",
            "Units for sale",
            "Investors in the period",
            "Sales in the period",
            "Collected in the period",
        ],
        rows=lines,
        ip=ip,
    )


# ------------------------------------------------- a submission's review and decision (R6)
# replaces the English-only Owner Submissions page of the old admin panel for the Control Center
WAITING = (PropertyStatus.draft, PropertyStatus.under_review)
DECISIONS = ("approve", "request_changes", "decline")
SUBMISSION_ACTIONS = (
    "property.create",
    "property.submit",
    "property.approve",
    "property.request_changes",
    "property.reject",
    "property.decline",
    "property.close",
)


async def _submission_prop(session: AsyncSession, prop_id: str, *, lock: bool = False) -> Property:
    """``lock``: to decide it, the row as it is now and held until the answer, so two people
    deciding at once are taken one after the other (the second finds it decided)."""
    try:
        pid = uuid.UUID(prop_id)
    except ValueError as exc:
        raise AppError("CC_NOT_FOUND", "Submission not found.", status_code=404) from exc
    if lock:
        p = await session.scalar(
            select(Property)
            .where(Property.id == pid)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    else:
        p = await session.get(Property, pid)
    if p is None or p.owner_id is None:
        raise AppError("CC_NOT_FOUND", "Submission not found.", status_code=404)
    return p


async def submission(session: AsyncSession, staff: Staff, prop_id: str) -> dict[str, Any]:
    """An owner's submission: where it stands, the owner, what was decided with its message,
    and whether this person can decide it now."""
    staff.require(AREA)
    p = await _submission_prop(session, prop_id)
    owner = await session.get(User, p.owner_id)
    kyc = await session.scalar(select(KycVerification).where(KycVerification.user_id == p.owner_id))
    docs = int(
        await session.scalar(select(func.count(Document.id)).where(Document.property_id == p.id))
        or 0
    )
    logs = list(
        await session.scalars(
            select(AuditLog)
            .where(
                AuditLog.entity_type == "property",
                AuditLog.entity_id == str(p.id),
                AuditLog.action.in_(SUBMISSION_ACTIONS),
            )
            .order_by(AuditLog.created_at, AuditLog.id)
        )
    )
    actors = {
        u.id: u
        for u in await session.scalars(
            select(User).where(among(User.id, {r.actor_id for r in logs if r.actor_id}))
        )
    } if logs else {}  # fmt: skip

    def entry(r: AuditLog) -> dict[str, Any]:
        after = r.after if isinstance(r.after, dict) else {}
        who = actors.get(r.actor_id)
        return {
            "at": _iso(r.created_at),
            "action": "property.resubmit"
            if r.action == "property.submit" and after.get("resubmission")
            else r.action,
            "by": staff.show(who.email, PERSONAL, "email") if who else None,
            "note": after.get("reason"),
        }

    waiting = p.status in WAITING
    return {
        "id": str(p.id),
        "title": p.title,
        "location": p.location,
        "state": submission_state(p),
        "status": p.status.value if hasattr(p.status, "value") else str(p.status),
        "submitted_at": _iso(p.submitted_at),
        "reviewed_at": _iso(p.reviewed_at),
        "documents": docs,
        "photos": len([u for u in (p.images or []) if isinstance(u, str)]),
        "owner": {
            "id": str(p.owner_id),
            "name": staff.show(owner.full_name, PERSONAL) if owner else None,
            "email": staff.show(owner.email, PERSONAL, "email") if owner else None,
            "kyc": None if kyc is None else str(getattr(kyc.status, "value", kyc.status)),
        },
        "test": is_test_listing(p),
        "can_decide": waiting and staff.can_act(AREA),
        "waiting": waiting,
        "history": [entry(r) for r in logs],
    }


async def decide(
    session: AsyncSession, staff: Staff, prop_id: str, action: str, note: str | None
) -> dict[str, Any]:
    """Approve (publish), ask for changes or decline an owner's submission. The owner sees the
    message in their dashboard and by email; approving goes through the publish checklist."""
    staff.require(AREA, act=True)
    if action not in DECISIONS:
        raise AppError("CC_BAD_STEP", "Unknown step.", status_code=422)
    p = await _submission_prop(session, prop_id, lock=True)
    if p.status not in WAITING:
        raise AppError("ALREADY_DECIDED", "This submission was already decided.", status_code=409)
    message = (note or "").strip()
    if action != "approve" and not message:
        raise AppError(
            "NOTE_REQUIRED",
            "Write the message to the owner: what to change, or why it is declined.",
            status_code=422,
        )
    try:
        await property_service.admin_moderate(
            session, actor_id=staff.user_id, prop_id=p.id, action=action, reason=message or None
        )
    except AppError as exc:
        if exc.code != "PUBLISH_BLOCKED":
            raise
        # the checklist's lines are built from the listing's figures; the headline is fixed
        # text the screen shows in its language, the lines follow as they are
        lines = [x.strip() for x in exc.message.split("\n- ")[1:] if x.strip()]
        raise AppError(
            "PUBLISH_BLOCKED",
            "This listing cannot be published yet. Complete the missing facts in the Listing "
            "Editor, or ask the owner for them with Request changes.",
            status_code=409,
            details={"blockers": lines},
        ) from exc
    await session.flush()
    return await submission(session, staff, prop_id)
