"""The certificates register and its watchlist (S-41, R-20).

Every certificate ever issued (``investment_certificates``): its number, holder, property,
units, state (valid / superseded / revoked), whether it is final or provisional (an
installment plan still being paid), what it traces to (DF-14: the purchase, trade, gift or
transfer behind the holding's last unit movement) and how often it was verified. The secret
verification code is never shown: it is the key to the public verification page.

Certificates are issued the moment units change hands (``certificate_auto``), best effort: one
that could not be issued is issued when the holder opens Certificates. The watchlist (REQ-088,
REQ-089) finds the holdings that need a look:

* ``missing``  units held, no valid certificate
* ``outdated`` the valid certificate no longer states the holding: other units, a plan paid
  off or started since (final / provisional), or the holder's name changed
* ``no_units`` a certificate still marked valid while its holder holds no unit (it reads as
  superseded on the verification page, which compares it with the ledger)

Test data (DF-02) is left out unless asked for: test holders and test listings.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import and_, case, exists, func, literal, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models import InvestmentCertificate, OwnershipLedger, Property
from app.models.identity import User
from app.models.installments import InstallmentPlan
from app.services.control.access import PERSONAL, Staff
from app.services.control.export import check_size, csv_download
from app.services.control.investor_file import _iso, _money
from app.services.control.properties import _is_test
from app.services.control.sql import among

AREA = "after_sales"
LIST_MAX = 500
STATES = ("valid", "superseded", "revoked")
PAYMENTS = ("final", "provisional", "unknown")
WATCH = ("missing", "outdated", "no_units")
_NO_NAME = "Capimax PropShare investor"  # certificate_service._holder_name for a nameless account
STATE_LABEL = {"valid": "Valid", "superseded": "Superseded", "revoked": "Revoked"}
PAYMENT_LABEL = {"final": "Final", "provisional": "Provisional", "unknown": "Not recorded"}
WHY_LABEL = {
    "units": "other units",
    "payment": "final or provisional changed",
    "name": "holder's name changed",
}
WATCH_LABEL = {
    "missing": "Units held, no valid certificate",
    "outdated": "The valid certificate no longer states the holding",
    "no_units": "Valid certificate, no unit held",
}


def _real(user_col, property_col, include_test: bool) -> list:
    if include_test:
        return []
    return [
        user_col.not_in(select(User.id).where(User.is_test.is_(True))),
        property_col.not_in(select(Property.id).where(_is_test())),
    ]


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


def _payment(col):
    """Certificates from before 0047 carry no payment state."""
    return func.coalesce(col, "unknown")


# --------------------------------------------------------------------------- S-41 register
def _register_cond(
    state: str, payment: str | None, property_id: uuid.UUID | None, include_test: bool
) -> list:
    C = InvestmentCertificate
    cond = _real(C.user_id, C.property_id, include_test)
    if state != "all":
        cond.append(C.status == state)
    if payment:
        cond.append(_payment(C.payment_status) == payment)
    if property_id:
        cond.append(C.property_id == property_id)
    return cond


def _check(state: str, payment: str | None, property_id: str | None) -> uuid.UUID | None:
    if state not in (*STATES, "all"):
        raise AppError("CC_BAD_FILTER", "Unknown certificate state.", status_code=422)
    if payment is not None and payment not in PAYMENTS:
        raise AppError("CC_BAD_FILTER", "Unknown payment state.", status_code=422)
    if not property_id:
        return None
    try:
        return uuid.UUID(property_id)
    except ValueError as exc:
        raise AppError("CC_BAD_FILTER", "Unknown property.", status_code=422) from exc


def _row(staff: Staff, c: InvestmentCertificate, users: dict) -> dict[str, Any]:
    return {
        "id": str(c.id),
        "number": c.number,
        "holder": _person(staff, users.get(c.user_id)),
        "property_id": str(c.property_id),
        "property": c.property_title,
        "units": c.units,
        "ownership": c.ownership,
        "value": _money(c.value),
        "state": c.status,
        "payment": c.payment_status or "unknown",
        "source_type": c.source_type,
        "source_id": str(c.source_id) if c.source_id else None,
        "issued_at": _iso(c.issued_at),
        "superseded_at": _iso(c.superseded_at),
        "revoked_at": _iso(c.revoked_at),
        "revocation_reason": c.revocation_reason,
        "verifications": c.verification_count,
        "last_verified_at": _iso(c.last_verified_at),
    }


async def register(
    session: AsyncSession,
    staff: Staff,
    *,
    state: str = "valid",
    payment: str | None = None,
    property_id: str | None = None,
    include_test: bool = False,
    limit: int | None = LIST_MAX,
) -> dict[str, Any]:
    staff.require(AREA)
    pid = _check(state, payment, property_id)
    C = InvestmentCertificate
    base = _real(C.user_id, C.property_id, include_test)
    if pid:
        base.append(C.property_id == pid)
    by_state = dict(
        (await session.execute(select(C.status, func.count(C.id)).where(*base).group_by(C.status)))
        .all()
    )  # fmt: skip
    # final / provisional among the certificates that stand today
    by_payment: dict[str, int] = {}
    for pay, n in await session.execute(
        select(C.payment_status, func.count(C.id))
        .where(*base, C.status == "valid")
        .group_by(C.payment_status)
    ):
        by_payment[pay or "unknown"] = by_payment.get(pay or "unknown", 0) + int(n)
    cond = _register_cond(state, payment, pid, include_test)
    total = int(await session.scalar(select(func.count(C.id)).where(*cond)) or 0)
    q = select(C).where(*cond).order_by(C.issued_at.desc(), C.id.desc())
    rows = list(await session.scalars(q.limit(limit) if limit else q))
    users = await _users(session, {c.user_id for c in rows})
    verified = int(
        await session.scalar(select(func.count(C.id)).where(*base, C.verification_count > 0)) or 0
    )
    return {
        "state": state,
        "payment": payment,
        "property_id": str(pid) if pid else None,
        "counts": {
            **{s: int(by_state.get(s, 0)) for s in STATES},
            "all": int(sum(by_state.values())),
        },
        "valid_by_payment": {p: int(by_payment.get(p, 0)) for p in PAYMENTS},
        "verified_once_or_more": verified,
        "total": total,
        "rows": [_row(staff, c, users) for c in rows],
        "properties": await _properties(session, include_test),
    }


async def _properties(session: AsyncSession, include_test: bool) -> list[dict[str, str]]:
    """The properties a filter can name: every one with a certificate or a unit held."""
    some = or_(
        Property.id.in_(select(InvestmentCertificate.property_id)),
        Property.id.in_(select(OwnershipLedger.property_id)),
    )
    test = [] if include_test else [Property.id.not_in(select(Property.id).where(_is_test()))]
    return [
        {"id": str(i), "title": t}
        for i, t in await session.execute(
            select(Property.id, Property.title).where(some, *test).order_by(Property.title)
        )
    ]


# --------------------------------------------------------------------------- watchlist
def _holdings(include_test: bool, pid: uuid.UUID | None = None):
    L = OwnershipLedger
    return (
        select(
            L.user_id.label("user_id"),
            L.property_id.label("property_id"),
            func.sum(L.units).label("units"),
        )
        .where(
            *_real(L.user_id, L.property_id, include_test),
            *([L.property_id == pid] if pid else []),
        )
        .group_by(L.user_id, L.property_id)
        .having(func.sum(L.units) > 0)
        .subquery()
    )


def _valid(include_test: bool, pid: uuid.UUID | None = None):
    C = InvestmentCertificate
    return (
        select(C)
        .where(
            C.status == "valid",
            *_real(C.user_id, C.property_id, include_test),
            *([C.property_id == pid] if pid else []),
        )
        .subquery()
    )


def _stage(user_col, property_col):
    """What the certificate should say today: provisional while a plan on it is being paid."""
    plan = exists().where(
        InstallmentPlan.investor_id == user_col,
        InstallmentPlan.property_id == property_col,
        InstallmentPlan.status == "active",
    )
    return case((plan, literal("provisional")), else_=literal("final"))


def _watch_queries(include_test: bool, pid: uuid.UUID | None = None) -> dict[str, Any]:
    """One query per kind, each row: (user_id, property_id, units held, certificate id)."""
    h, v = _holdings(include_test, pid), _valid(include_test, pid)
    # Python's str.strip() (``_holder_name``): every kind of white space, not spaces only
    trimmed = func.regexp_replace(User.full_name, r"^[\s\u00a0]+|[\s\u00a0]+$", "", "g")
    name = func.coalesce(func.nullif(trimmed, ""), _NO_NAME)
    missing = (
        select(h.c.user_id, h.c.property_id, h.c.units, literal(None).label("cert_id"))
        .select_from(h)
        .outerjoin(v, and_(v.c.user_id == h.c.user_id, v.c.property_id == h.c.property_id))
        .where(v.c.id.is_(None))
    )
    outdated = (
        select(h.c.user_id, h.c.property_id, h.c.units, v.c.id.label("cert_id"))
        .select_from(h)
        .join(v, and_(v.c.user_id == h.c.user_id, v.c.property_id == h.c.property_id))
        .join(User, User.id == h.c.user_id)
        .where(
            or_(
                v.c.units != h.c.units,
                func.coalesce(v.c.payment_status, "final") != _stage(h.c.user_id, h.c.property_id),
                v.c.holder_name != name,
            )
        )
    )
    no_units = (
        select(v.c.user_id, v.c.property_id, literal(0).label("units"), v.c.id.label("cert_id"))
        .select_from(v)
        .outerjoin(h, and_(h.c.user_id == v.c.user_id, h.c.property_id == v.c.property_id))
        .where(h.c.user_id.is_(None))
    )
    return {"missing": missing, "outdated": outdated, "no_units": no_units}


async def watchlist(
    session: AsyncSession,
    staff: Staff,
    *,
    kind: str = "missing",
    property_id: str | None = None,
    include_test: bool = False,
    limit: int | None = LIST_MAX,
) -> dict[str, Any]:
    staff.require(AREA)
    if kind not in WATCH:
        raise AppError("CC_BAD_FILTER", "Unknown watchlist kind.", status_code=422)
    queries = _watch_queries(include_test, _check("all", None, property_id))
    counts = {
        k: int(await session.scalar(select(func.count()).select_from(q.subquery())) or 0)
        for k, q in queries.items()
    }
    q = queries[kind].order_by("user_id", "property_id")
    found = (await session.execute(q.limit(limit) if limit else q)).all()
    users = await _users(session, {r.user_id for r in found})
    props = {
        p.id: p.title
        for p in await session.scalars(
            select(Property).where(among(Property.id, {r.property_id for r in found}))
        )
    } if found else {}  # fmt: skip
    certs = {
        c.id: c
        for c in await session.scalars(
            select(InvestmentCertificate).where(
                among(InvestmentCertificate.id, {r.cert_id for r in found if r.cert_id})
            )
        )
    } if any(r.cert_id for r in found) else {}  # fmt: skip
    plans = set(
        (
            await session.execute(
                select(InstallmentPlan.investor_id, InstallmentPlan.property_id).where(
                    InstallmentPlan.status == "active",
                    among(InstallmentPlan.investor_id, {r.user_id for r in found}),
                )
            )
        ).all()
    ) if found else set()  # fmt: skip

    def why(r) -> list[str]:
        c = certs.get(r.cert_id)
        if kind != "outdated" or c is None:
            return []
        u = users.get(r.user_id)
        out = []
        if c.units != r.units:
            out.append("units")
        stage = "provisional" if (r.user_id, r.property_id) in plans else "final"
        if (c.payment_status or "final") != stage:
            out.append("payment")
        if c.holder_name != (((u.full_name or "").strip() if u else "") or _NO_NAME):
            out.append("name")
        return out

    return {
        "kind": kind,
        "counts": counts,
        "total": counts[kind],
        "rows": [
            {
                "holder": _person(staff, users.get(r.user_id)),
                "property_id": str(r.property_id),
                "property": props.get(r.property_id),
                "units_held": int(r.units),
                "certificate": None
                if r.cert_id not in certs
                else {
                    "id": str(r.cert_id),
                    "number": certs[r.cert_id].number,
                    "units": certs[r.cert_id].units,
                    "payment": certs[r.cert_id].payment_status or "unknown",
                    "issued_at": _iso(certs[r.cert_id].issued_at),
                },
                "why": why(r),
            }
            for r in found
        ],
    }


# --------------------------------------------------------------------------- R-20
def _who(p: dict | None) -> str:
    return " · ".join(x for x in ((p or {}).get("name"), (p or {}).get("email")) if x)


async def register_csv(
    session: AsyncSession,
    staff: Staff,
    *,
    state: str = "all",
    payment: str | None = None,
    property_id: str | None = None,
    include_test: bool = False,
    ip: str | None = None,
) -> tuple[bytes, str]:
    """R-20: the register (the filters on screen) and, below it, the watchlist in full."""
    staff.require_export(AREA)
    pid = _check(state, payment, property_id)
    C = InvestmentCertificate
    n_reg = int(
        await session.scalar(
            select(func.count(C.id)).where(*_register_cond(state, payment, pid, include_test))
        )
        or 0
    )
    head = await watchlist(
        session, staff, property_id=property_id, include_test=include_test, limit=1
    )
    check_size(n_reg + sum(head["counts"].values()))
    reg = await register(
        session, staff, state=state, payment=payment, property_id=property_id,
        include_test=include_test, limit=None,
    )  # fmt: skip
    watch = [
        (k, await watchlist(
            session, staff, kind=k, property_id=property_id, include_test=include_test,
            limit=None,
        ))
        for k in WATCH
    ]  # fmt: skip
    header = [
        "Section",
        "Certificate number",
        "Holder",
        "Property",
        "Units",
        "Share",
        "Value (USD)",
        "State",
        "Final / provisional",
        "Source",
        "Source id",
        "Issued (UTC)",
        "Superseded / revoked (UTC)",
        "Verifications",
        "Last verified (UTC)",
        "Why on the watchlist",
    ]
    rows: list[list[Any]] = []
    for r in reg["rows"]:
        rows.append(
            ["Certificate", r["number"], _who(r["holder"]), r["property"], r["units"],
             r["ownership"], r["value"], STATE_LABEL.get(r["state"], r["state"]),
             PAYMENT_LABEL.get(r["payment"], r["payment"]), r["source_type"] or "",
             r["source_id"] or "", r["issued_at"], r["revoked_at"] or r["superseded_at"] or "",
             r["verifications"], r["last_verified_at"] or "", ""]
        )  # fmt: skip
    for k, w in watch:
        for r in w["rows"]:
            c = r["certificate"] or {}
            rows.append(
                [f"Watchlist: {WATCH_LABEL[k]}", c.get("number", ""), _who(r["holder"]),
                 r["property"] or "", r["units_held"], "", "", "", c.get("payment", ""),
                 "", "", c.get("issued_at", ""), "", "", "",
                 ", ".join(WHY_LABEL[w] for w in r["why"])]
            )  # fmt: skip
    filters = [f"state={state}"]
    if payment:
        filters.append(f"payment={payment}")
    if pid:
        filters.append(f"property={pid} (register and watchlist)")
    filters.append("test data included" if include_test else "test data left out")
    return await csv_download(
        session,
        staff,
        list_key="certificates",
        title="Certificates register and watchlist",
        entity_type="investment_certificate",
        filters_text=", ".join(filters),
        header=header,
        rows=rows,
        ip=ip,
    )
