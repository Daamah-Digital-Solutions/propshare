"""S-09: one search box for the Control Center (P2-5).

Accounts (name, email, phone), properties (title, slug, city), withdrawals (WD-), transfers
(TR-), certificates (number or verification code), tickets and cases (number, subject), gateway
and bank-transfer payments (gateway id or the member's reference), and any of these by id.

* Results come only from the areas the person's role opens, grouped by type.
* Matching on a name, an email, a phone, a ticket subject or a member's own bank-transfer
  reference (free text, often a name) is done only for a role that sees personal data: for any
  other, a hit would confirm that a person is on the platform. Such a role finds a ticket by its
  number and a transfer payment by its whole reference, and sees no subject.
* References made by the platform (WD-, TR-, PSC-, CPX-) are matched from their start, in
  capitals as they are made, so an index serves them (0067); an id is looked up by itself.
* Personal data in a result is shown through ``Staff.show``, as on every list.
* What the person typed is matched literally (``%`` and ``_`` are not wildcards).
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import ColumnElement, false, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import noload

from app.models import Property
from app.models.certificates import InvestmentCertificate
from app.models.identity import User
from app.models.payments import Payment
from app.models.support import SupportTicket
from app.models.transfers import Transfer
from app.models.withdrawals import Withdrawal
from app.services.control.access import PERSONAL, Staff

LIMIT = 8
MIN_CHARS = 2
MAX_CHARS = 100

# type -> (label, area); the order results are shown in
GROUPS: dict[str, tuple[str, str]] = {
    "account": ("Accounts", "parties"),
    "property": ("Properties", "properties"),
    "withdrawal": ("Withdrawals", "finance"),
    "payment": ("Payments", "finance"),
    "transfer": ("Transfers", "after_sales"),
    "certificate": ("Certificates", "after_sales"),
    "ticket": ("Tickets and cases", "support"),
    # the records sections (client letter 2026-12-15)
    "expense": ("Expenses", "costs"),
    "fee": ("Service provider fees", "costs"),
    "provider": ("Service providers", "costs"),
    "asset": ("Technical assets", "tech"),
    "right": ("Rights and ownership", "rights"),
    "document": ("Records documents", ""),
}


def _person(staff: Staff, name: str | None, email: str | None) -> str:
    shown = (staff.show(name, PERSONAL), staff.show(email, PERSONAL, "email"))
    return " · ".join(p for p in shown if p) or "—"


def _either(cond: ColumnElement[bool], col, as_id: uuid.UUID | None) -> ColumnElement[bool]:
    """An id is looked up by its key alone: no text field holds one."""
    return col == as_id if as_id else cond


async def _rows(session: AsyncSession, stmt) -> list:
    return list((await session.execute(stmt.limit(LIMIT + 1))).all())


async def search(session: AsyncSession, staff: Staff, q: str) -> dict[str, Any]:
    q = " ".join((q or "").split())[:MAX_CHARS]
    if len(q) < MIN_CHARS:
        return {"q": q, "groups": []}
    try:
        as_id: uuid.UUID | None = uuid.UUID(q)
    except ValueError:
        as_id = None
    personal = PERSONAL in staff.sees
    out: dict[str, list[dict[str, Any]]] = {}

    def has(col) -> ColumnElement[bool]:
        return col.icontains(q, autoescape=True)

    def ref(col) -> ColumnElement[bool]:
        return col.startswith(q.upper(), autoescape=True)

    def starts(col) -> ColumnElement[bool]:
        return col.startswith(q, autoescape=True)

    if staff.can_view("parties") and (personal or as_id):
        cond = or_(has(User.email), has(User.full_name), has(User.phone)) if personal else false()
        rows = await _rows(
            session,
            select(User).where(_either(cond, User.id, as_id)).order_by(User.created_at.desc()),
        )
        out["account"] = [
            {
                "id": str(u.id),
                "title": _person(staff, u.full_name, u.email),
                "detail": "Closed" if u.closed_at else None,
                "test": u.is_test,
            }
            for (u,) in rows
        ]

    if staff.can_view("properties"):
        cond = or_(has(Property.title), has(Property.slug), has(Property.city))
        rows = await _rows(
            session,
            select(Property)
            .where(_either(cond, Property.id, as_id))
            .order_by(Property.created_at.desc()),
        )
        out["property"] = [
            {
                "id": str(p.id),
                "title": p.title,
                "detail": " · ".join(x for x in (str(p.status), p.city or p.location) if x),
                "test": p.is_test,
            }
            for (p,) in rows
        ]

    if staff.can_view("finance"):
        rows = await _rows(
            session,
            select(Withdrawal, User.full_name, User.email)
            .options(noload(Withdrawal.user))  # the two fields come with the row
            .join(User, User.id == Withdrawal.user_id)
            .where(_either(ref(Withdrawal.reference), Withdrawal.id, as_id))
            .order_by(Withdrawal.created_at.desc()),
        )
        out["withdrawal"] = [
            {
                "id": str(w.id),
                "account_id": str(w.user_id),
                "title": f"{w.reference or 'Withdrawal'} · {w.amount} USD · {w.status}",
                "detail": _person(staff, name, email),
            }
            for w, name, email in rows
        ]
        member_ref = Payment.raw_payload["reference"].astext
        cond = or_(
            starts(Payment.provider_payment_id),
            member_ref.icontains(q, autoescape=True) if personal else member_ref == q,
        )
        rows = await _rows(
            session,
            select(Payment, User.full_name, User.email)
            .join(User, User.id == Payment.user_id)
            .where(_either(cond, Payment.id, as_id))
            .order_by(Payment.created_at.desc()),
        )
        out["payment"] = [
            {
                "id": str(p.id),
                "account_id": str(p.user_id),
                "title": f"{p.provider} · {p.amount} {p.currency} · {p.status}",
                "detail": _person(staff, name, email),
            }
            for p, name, email in rows
        ]

    if staff.can_view("after_sales"):
        cond = ref(Transfer.reference)
        if personal:
            cond = or_(cond, has(Transfer.recipient_email), has(Transfer.recipient_name))
        rows = await _rows(
            session,
            select(Transfer)
            .where(_either(cond, Transfer.id, as_id))
            .order_by(Transfer.created_at.desc()),
        )
        out["transfer"] = [
            {
                "id": str(t.id),
                "account_id": str(t.sender_id),
                "title": f"{t.reference} · {t.asset} · {t.amount} USD · {t.status}",
                "detail": "To " + _person(staff, t.recipient_name, t.recipient_email),
            }
            for (t,) in rows
        ]
        cond = or_(
            ref(InvestmentCertificate.number), starts(InvestmentCertificate.verification_code)
        )
        rows = await _rows(
            session,
            select(InvestmentCertificate)
            .where(_either(cond, InvestmentCertificate.id, as_id))
            .order_by(InvestmentCertificate.issued_at.desc()),
        )
        out["certificate"] = [
            {
                "id": str(c.id),
                "account_id": str(c.user_id),
                "title": f"{c.number} · {c.units} units · {c.status}",
                "detail": f"{c.property_title} · {staff.show(c.holder_name, PERSONAL)}",
            }
            for (c,) in rows
        ]

    if staff.can_view("support"):
        cond = ref(SupportTicket.ticket_no)
        if personal:
            cond = or_(cond, has(SupportTicket.subject))
        rows = await _rows(
            session,
            select(SupportTicket)
            .where(_either(cond, SupportTicket.id, as_id))
            .order_by(SupportTicket.created_at.desc()),
        )
        out["ticket"] = [
            {
                "id": str(t.id),
                "account_id": str(t.user_id) if t.user_id else None,
                "title": f"{t.ticket_no} · {t.subject or ''}".strip(" ·")
                if personal
                else t.ticket_no,
                "detail": f"{'Operational case' if t.kind == 'ops_case' else 'Ticket'}"
                f" · {t.status}",
            }
            for (t,) in rows
        ]

    out.update(await _records(session, staff, q, as_id, has, ref))

    groups = []
    for kind, (label, area) in GROUPS.items():
        items = out.get(kind)
        if items:
            groups.append(
                {
                    "type": kind,
                    "label": label,
                    "area": area,
                    "items": items[:LIMIT],
                    "more": len(items) > LIMIT,
                }
            )
    return {"q": q, "groups": groups}


async def _records(session: AsyncSession, staff: Staff, q: str, as_id, has, ref) -> dict[str, list]:
    """The records sections: expenses, fees, providers, assets, rights by their reference (EXP-,
    FEE-, PRV-, AST-, RNW-, RGT-) or their words, and their documents (DOC-) by reference, title
    or number, each only where the role opens its section."""
    from app.models import (
        CcFile,
        Expense,
        Provider,
        ProviderFee,
        RightsRecord,
        TechAsset,
        TechRenewal,
    )
    from app.services.control.rec_files import SECTION_AREA

    out: dict[str, list[dict[str, Any]]] = {}
    if staff.can_view("costs"):
        rows = await _rows(
            session,
            select(Expense)
            .where(_either(or_(ref(Expense.ref), has(Expense.description)), Expense.id, as_id))
            .order_by(Expense.expense_date.desc()),
        )
        out["expense"] = [
            {
                "id": str(e.id),
                "title": f"{e.ref} · {e.description or ''}".strip(" ·"),
                "detail": f"{e.total} {e.currency} · {e.status}",
            }
            for (e,) in rows
        ]
        rows = await _rows(
            session,
            select(ProviderFee, Provider.name)
            .join(Provider, Provider.id == ProviderFee.provider_id)
            .where(
                _either(
                    or_(
                        ref(ProviderFee.ref),
                        has(Provider.name),
                        has(ProviderFee.service),
                        has(ProviderFee.operation_ref),
                        has(ProviderFee.source_ref),
                    ),
                    ProviderFee.id,
                    as_id,
                )
            )
            .order_by(ProviderFee.fee_date.desc()),
        )
        out["fee"] = [
            {
                "id": str(f.id),
                "title": f"{f.ref} · {name}",
                "detail": f"{f.total} {f.currency} · {f.kind}",
            }
            for (f, name) in rows
        ]
        rows = await _rows(
            session,
            select(Provider)
            .where(_either(or_(ref(Provider.ref), has(Provider.name)), Provider.id, as_id))
            .order_by(Provider.name),
        )
        out["provider"] = [
            {"id": str(p.id), "title": f"{p.ref} · {p.name}", "detail": None} for (p,) in rows
        ]
    if staff.can_view("tech"):
        renewal = select(TechRenewal.asset_id).where(ref(TechRenewal.ref))
        rows = await _rows(
            session,
            select(TechAsset)
            .where(
                _either(
                    or_(
                        ref(TechAsset.ref),
                        has(TechAsset.name),
                        has(TechAsset.subscription_no),
                        TechAsset.id.in_(renewal),
                    ),
                    TechAsset.id,
                    as_id,
                )
            )
            .order_by(TechAsset.name),
        )
        out["asset"] = [
            {"id": str(a.id), "title": f"{a.ref} · {a.name}", "detail": a.status} for (a,) in rows
        ]
    if staff.can_view("rights"):
        rows = await _rows(
            session,
            select(RightsRecord)
            .where(
                _either(
                    or_(
                        ref(RightsRecord.ref),
                        has(RightsRecord.title),
                        has(RightsRecord.holder),
                        has(RightsRecord.document_no),
                    ),
                    RightsRecord.id,
                    as_id,
                )
            )
            .order_by(RightsRecord.title),
        )
        out["right"] = [
            {
                "id": str(r.id),
                "title": f"{r.ref} · {r.title}",
                "detail": f"{r.subject_type} · {r.right_type}",
            }
            for (r,) in rows
        ]
    sections = [s for s, area in SECTION_AREA.items() if staff.can_view(area)]
    if sections:
        rows = await _rows(
            session,
            select(CcFile)
            .where(
                CcFile.section.in_(sections),
                CcFile.is_current,
                _either(
                    or_(
                        ref(CcFile.ref),
                        has(CcFile.title),
                        has(CcFile.doc_number),
                        has(CcFile.filename),
                    ),
                    CcFile.id,
                    as_id,
                ),
            )
            .order_by(CcFile.uploaded_at.desc()),
        )
        # a renewal's document opens its asset's file
        renewal_ids = [f.record_id for (f,) in rows if f.section == "renewal"]
        asset_of = (
            dict((await session.execute(
                select(TechRenewal.id, TechRenewal.asset_id).where(TechRenewal.id.in_(renewal_ids))
            )).all())
            if renewal_ids
            else {}
        )  # fmt: skip
        out["document"] = [
            {
                "id": str(f.id),
                "record_id": str(asset_of.get(f.record_id, f.record_id)),
                "section": "asset" if f.section == "renewal" else f.section,
                "title": f"{f.ref} · {f.title or f.filename}",
                "detail": f"{f.section} · {f.doc_type} · v{f.version}",
            }
            for (f,) in rows
        ]
    return out
