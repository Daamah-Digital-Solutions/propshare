"""Service providers' fees (client letter 2026-12-15, R2: FEE-1 … FEE-7).

A fee (FEE-) is entered by hand, read from a file (CSV / Excel on the template), read from
Stripe (its balance transactions: gross, fee and net of each operation), or estimated from our own
records where a provider tells us nothing (NOWPayments: our payments x the agreed rate; Sumsub:
the month's verifications x the agreed price). An estimate says so until the invoice is entered.

* The source's own reference is kept: ``provider + source_ref`` is unique, so the same fee is never
  recorded twice, whichever way it comes in (FEE-5).
* A fee taken from a payment shows the gross amount, the fee and the net received, who bore it, and
  the payment, investor and property it belongs to (FEE-4).
* A refund or a reversal lowers the cost, an adjustment either way (FEE-6). A fee entered by
  mistake is voided with its reason: kept, counted nowhere.
* Fees are posted to ONE expense (same provider and currency): they then count through that expense
  only (EXP-LINK).
* The report sets each provider's cost against the platform revenue lines it serves (FEE-7).
"""

from __future__ import annotations

import csv
import datetime as dt
import decimal
import io
import logging
import uuid
from typing import Any

import httpx
from sqlalchemy import Select, case, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import write_audit
from app.core.config import get_settings
from app.core.errors import AppError
from app.models import CcList, Expense, Payment, Provider, ProviderFee
from app.models.compliance import KycWebhookEvent
from app.services.control import rec_expenses, rec_files, rec_providers
from app.services.control.access import PERSONAL, Staff
from app.services.control.rec_common import (
    CENT,
    as_uuid,
    choice,
    currency,
    day,
    iso,
    like,
    list_id,
    money,
    money_dict,
    names,
    property_ref,
    property_titles,
    text,
    today,
)

log = logging.getLogger(__name__)
AREA = "costs"
KINDS = ("fee", "refund", "adjustment", "reversal")
BORNE = ("platform", "investor", "owner", "shared")
PAY_STATES = ("unpaid", "paid", "deducted")
SOURCES = ("manual", "file", "stripe", "nowpayments", "sumsub_estimate")
ZERO = decimal.Decimal("0.00")
_SIGNED = case((ProviderFee.kind.in_(("refund", "reversal")), -1), else_=1)


def signed_usd() -> Any:
    """A fee's cost in USD: a refund or a reversal lowers it."""
    return ProviderFee.total_usd * _SIGNED


def _snapshot(f: ProviderFee) -> dict[str, Any]:
    keys = (
        "provider_id",
        "service",
        "kind",
        "basis",
        "platform_id",
        "entity_id",
        "currency",
        "amount",
        "tax",
        "total",
        "fx_rate",
        "fx_date",
        "total_usd",
        "fee_date",
        "invoice_date",
        "due_date",
        "paid_date",
        "payment_status",
        "operation_ref",
        "gross_amount",
        "net_amount",
        "borne_by",
        "payment_id",
        "investor_id",
        "property_id",
        "source",
        "source_ref",
        "estimated",
        "expense_id",
        "void_reason",
        "notes",
    )
    return {k: iso(getattr(f, k)) for k in keys}


async def _payment_links(session: AsyncSession, f: ProviderFee) -> None:
    """A fee on one of our payments names the investor who paid and the property it was for."""
    if f.payment_id is None:
        return
    pay = await session.get(Payment, f.payment_id)
    if pay is None:
        raise AppError("CC_NOT_FOUND", "Payment not found.", status_code=404)
    f.investor_id = f.investor_id or pay.user_id
    if f.property_id is None:
        from app.models import InstallmentPlan, Investment

        prop = None
        if pay.related_investment_id:
            prop = await session.scalar(
                select(Investment.property_id).where(Investment.id == pay.related_investment_id)
            )
        if prop is None and pay.related_plan_id:
            prop = await session.scalar(
                select(InstallmentPlan.property_id).where(InstallmentPlan.id == pay.related_plan_id)
            )
        f.property_id = prop


async def _apply(
    session: AsyncSession, f: ProviderFee, body: dict[str, Any], *, posted: bool
) -> None:
    money_keys = {"currency", "amount", "tax", "kind", "fx_rate", "fee_date"}
    if posted and money_keys & set(body):
        raise AppError(
            "CC_FEE_POSTED",
            "This fee is posted to an expense: its amount is changed there, "
            "or cancel that expense first.",
            status_code=409,
        )
    old_currency, old_date = f.currency, f.fee_date
    if "provider_id" in body:
        pid = as_uuid(body.get("provider_id"), "Provider")
        if pid is None or await session.get(Provider, pid) is None:
            raise AppError(
                "CC_MISSING",
                "Provider is required.",
                status_code=422,
                details={"field": "Provider"},
            )
        f.provider_id = pid
    if "service" in body:
        f.service = text(body.get("service"), 200)
    if "kind" in body:
        f.kind = choice(body.get("kind"), KINDS, "Kind", "fee")
    if "basis" in body:
        f.basis = (
            None
            if body.get("basis") in (None, "")
            else choice(body.get("basis"), rec_providers.BASES, "Charged")
        )
    if "platform_id" in body:
        f.platform_id = await list_id(
            session, "platform", body.get("platform_id"), "Platform", keep=f.platform_id
        )
    if "entity_id" in body:
        f.entity_id = await list_id(
            session, "entity", body.get("entity_id"), "Legal entity", keep=f.entity_id
        )
    if "currency" in body:
        f.currency = currency(body.get("currency"))
    if "amount" in body:
        f.amount = money(body.get("amount"), "Fee", signed=(f.kind == "adjustment"))  # type: ignore[assignment]
    if "tax" in body:
        f.tax = money(body.get("tax") or "0", "Tax")  # type: ignore[assignment]
    for k, what in (
        ("fee_date", "Fee date"),
        ("invoice_date", "Invoice date"),
        ("due_date", "Due date"),
        ("paid_date", "Paid on"),
        ("period_start", "Period from"),
        ("period_end", "Period to"),
    ):
        if k in body:
            v = day(body.get(k), what, allow_none=(k != "fee_date"))
            setattr(f, k, v)
    if "payment_status" in body:
        f.payment_status = choice(body.get("payment_status"), PAY_STATES, "Payment state", "unpaid")
    if "operation_ref" in body:
        f.operation_ref = text(body.get("operation_ref"), 200)
    for k, what in (("gross_amount", "Gross amount"), ("net_amount", "Net received")):
        if k in body:
            setattr(f, k, money(body.get(k), what, allow_none=True, signed=True))
    if "borne_by" in body:
        f.borne_by = choice(body.get("borne_by"), BORNE, "Borne by", "platform")
    if "payment_id" in body:
        f.payment_id = as_uuid(body.get("payment_id"), "Payment")
        if f.payment_id is not None and await session.get(Payment, f.payment_id) is None:
            raise AppError("CC_NOT_FOUND", "Payment not found.", status_code=404)
    if "investor_id" in body:
        f.investor_id = as_uuid(body.get("investor_id"), "Investor")
    if "property_id" in body:
        f.property_id = await property_ref(session, body.get("property_id"))
    if "source_ref" in body and f.source in ("manual", "file"):
        f.source_ref = text(body.get("source_ref"), 200)
    if "estimated" in body:
        f.estimated = bool(body["estimated"])
    if "notes" in body:
        f.notes = text(body.get("notes"), 4000)
    if f.kind != "adjustment" and f.amount is not None and f.amount < 0:
        raise AppError(
            "CC_BAD_AMOUNT",
            "Only an adjustment is negative; a refund is entered as a positive amount.",
            status_code=422,
        )
    if f.fee_date is None or f.amount is None:
        raise AppError("CC_MISSING", "Fee date and amount are required.", status_code=422)
    f.tax = f.tax if f.tax is not None else ZERO
    f.total = (decimal.Decimal(f.amount) + decimal.Decimal(f.tax)).quantize(CENT)
    if f.gross_amount is not None and f.net_amount is None:
        f.net_amount = (f.gross_amount - f.total).quantize(CENT)
    await _payment_links(session, f)
    await rec_expenses.reconvert(session, f, f.fee_date, body, old_currency, old_date)


async def _insert(session: AsyncSession, f: ProviderFee) -> bool:
    """Add the fee; False when its source reference is already recorded for the provider."""
    session.add(f)
    try:
        async with session.begin_nested():
            await session.flush()
    except IntegrityError:
        if f in session:
            session.expunge(f)
        return False
    return True


async def create(
    session: AsyncSession, staff: Staff, body: dict[str, Any], ip: str | None
) -> dict[str, Any]:
    staff.require(AREA, act=True)
    f = ProviderFee(
        source="manual",
        currency="USD",
        tax=ZERO,
        kind="fee",
        borne_by="platform",
        payment_status="unpaid",
        created_by=staff.user_id,
    )
    body = {"fee_date": body.get("fee_date") or today().isoformat(), **body}
    if "provider_id" not in body:
        body["provider_id"] = None
    await _apply(session, f, body, posted=False)
    if not await _insert(session, f):
        raise AppError(
            "CC_FEE_DUPLICATE",
            "This provider already has a fee with this reference.",
            status_code=409,
        )
    await write_audit(
        session,
        action="cc.fee_recorded",
        entity_type="cc_fee",
        entity_id=str(f.id),
        actor_id=staff.user_id,
        after={**_snapshot(f), "ref": f.ref},
        ip=ip,
    )
    return await fee(session, staff, f.id)


async def _lock(session: AsyncSession, fee_id: Any) -> ProviderFee:
    fid = as_uuid(fee_id, "Fee")
    f = (
        await session.execute(select(ProviderFee).where(ProviderFee.id == fid).with_for_update())
    ).scalar_one_or_none()
    if f is None:
        raise AppError("CC_NOT_FOUND", "Fee not found.", status_code=404)
    return f


async def update(
    session: AsyncSession, staff: Staff, fee_id: Any, body: dict[str, Any], ip: str | None
) -> dict[str, Any]:
    staff.require(AREA, act=True)
    f = await _lock(session, fee_id)
    if f.void_reason:
        raise AppError("CC_FEE_VOID", "A voided fee is not changed.", status_code=409)
    before = _snapshot(f)
    await _apply(session, f, body, posted=f.expense_id is not None)
    after = _snapshot(f)
    changed = {k for k in after if after[k] != before[k]}
    if changed:
        f.updated_at = dt.datetime.now(dt.UTC)
        try:
            async with session.begin_nested():
                await session.flush()
        except IntegrityError:
            raise AppError(
                "CC_FEE_DUPLICATE",
                "This provider already has a fee with this reference.",
                status_code=409,
            ) from None
        await write_audit(
            session,
            action="cc.fee_changed",
            entity_type="cc_fee",
            entity_id=str(f.id),
            actor_id=staff.user_id,
            before={k: before[k] for k in changed},
            after={k: after[k] for k in changed},
            ip=ip,
        )
    return await fee(session, staff, f.id)


async def void(
    session: AsyncSession, staff: Staff, fee_id: Any, reason: Any, ip: str | None
) -> dict[str, Any]:
    staff.require(AREA, act=True)
    f = await _lock(session, fee_id)
    if f.expense_id is not None:
        raise AppError(
            "CC_FEE_POSTED",
            "This fee is posted to an expense: cancel that expense first.",
            status_code=409,
        )
    if f.void_reason:
        raise AppError("CC_FEE_VOID", "This fee is already voided.", status_code=409)
    f.void_reason = text(reason, 1000)
    if not f.void_reason:
        raise AppError("CC_MISSING", "Say why the fee is voided.", status_code=422)
    f.updated_at = dt.datetime.now(dt.UTC)
    await session.flush()
    await write_audit(
        session,
        action="cc.fee_voided",
        entity_type="cc_fee",
        entity_id=str(f.id),
        actor_id=staff.user_id,
        after={"reason": f.void_reason},
        ip=ip,
    )
    return await fee(session, staff, f.id)


# --- reading --------------------------------------------------------------------------------- #
def _filters(q: Select, f: dict[str, Any]) -> Select:
    start, end = day(f.get("start"), "From"), day(f.get("end"), "To")
    if start:
        q = q.where(ProviderFee.fee_date >= start)
    if end:
        q = q.where(ProviderFee.fee_date <= end)
    for key, col in (
        ("provider", ProviderFee.provider_id),
        ("platform", ProviderFee.platform_id),
        ("entity", ProviderFee.entity_id),
        ("property", ProviderFee.property_id),
        ("investor", ProviderFee.investor_id),
        ("payment", ProviderFee.payment_id),
        ("expense", ProviderFee.expense_id),
    ):
        if f.get(key):
            q = q.where(col == as_uuid(f[key], key.title()))
    for key, col, allowed in (
        ("kind", ProviderFee.kind, KINDS),
        ("source", ProviderFee.source, SOURCES),
        ("payment_status", ProviderFee.payment_status, PAY_STATES),
        ("borne_by", ProviderFee.borne_by, BORNE),
    ):
        if f.get(key) in allowed:
            q = q.where(col == f[key])
    if f.get("service"):
        q = q.where(func.lower(ProviderFee.service) == str(f["service"]).lower())
    if f.get("posted") == "yes":
        q = q.where(ProviderFee.expense_id.is_not(None))
    elif f.get("posted") == "no":
        q = q.where(ProviderFee.expense_id.is_(None))
    if f.get("estimated") in ("yes", "no"):
        q = q.where(ProviderFee.estimated.is_(f["estimated"] == "yes"))
    if f.get("void") == "yes":
        q = q.where(ProviderFee.void_reason.is_not(None))
    elif f.get("void") != "all":
        q = q.where(ProviderFee.void_reason.is_(None))
    cond = like(
        [
            ProviderFee.ref,
            ProviderFee.service,
            ProviderFee.operation_ref,
            ProviderFee.source_ref,
            ProviderFee.notes,
        ],
        f.get("q"),
    )
    if cond is not None:
        q = q.where(cond)
    return q


async def _shape(
    session: AsyncSession, staff: Staff, rows_: list[ProviderFee]
) -> list[dict[str, Any]]:
    from app.models.identity import User

    lists = await names(session, {i for r in rows_ for i in (r.platform_id, r.entity_id)})
    provs = dict(
        (
            await session.execute(
                select(Provider.id, Provider.name).where(
                    Provider.id.in_({r.provider_id for r in rows_} or {uuid.uuid4()})
                )
            )
        ).all()
    )
    props = await property_titles(session, {r.property_id for r in rows_})
    inv_ids = {r.investor_id for r in rows_ if r.investor_id}
    investors = {
        r.id: (r.full_name, r.email)
        for r in (
            await session.execute(
                select(User.id, User.full_name, User.email).where(
                    User.id.in_(inv_ids or {uuid.uuid4()})
                )
            )
        ).all()
    }
    exp_ids = {r.expense_id for r in rows_ if r.expense_id}
    exps = dict(
        (
            await session.execute(
                select(Expense.id, Expense.ref).where(Expense.id.in_(exp_ids or {uuid.uuid4()}))
            )
        ).all()
    )
    files = await rec_files.counts(session, "fee", [r.id for r in rows_])
    out = []
    for r in rows_:
        inv = investors.get(r.investor_id)
        out.append(
            {
                "id": str(r.id),
                "ref": r.ref,
                "provider": {"id": str(r.provider_id), "name": provs.get(r.provider_id)},
                "service": r.service,
                "kind": r.kind,
                "basis": r.basis,
                "platform": lists.get(r.platform_id),
                "entity": lists.get(r.entity_id),
                **money_dict(r),
                "cost_usd": None
                if r.total_usd is None
                else str(r.total_usd * (-1 if r.kind in ("refund", "reversal") else 1)),
                "fee_date": iso(r.fee_date),
                "invoice_date": iso(r.invoice_date),
                "due_date": iso(r.due_date),
                "paid_date": iso(r.paid_date),
                "payment_status": r.payment_status,
                "operation_ref": r.operation_ref,
                "gross_amount": iso(r.gross_amount),
                "net_amount": iso(r.net_amount),
                "borne_by": r.borne_by,
                "payment_id": iso(r.payment_id),
                "investor": None
                if inv is None
                else {
                    "id": str(r.investor_id),
                    "name": staff.show(inv[0], PERSONAL),
                    "email": staff.show(inv[1], PERSONAL, "email"),
                },
                "property": {"id": str(r.property_id), "title": props.get(r.property_id)}
                if r.property_id
                else None,
                "source": r.source,
                "source_ref": r.source_ref,
                "estimated": r.estimated,
                "period_start": iso(r.period_start),
                "period_end": iso(r.period_end),
                "expense": {"id": str(r.expense_id), "ref": exps.get(r.expense_id)}
                if r.expense_id
                else None,
                "void_reason": r.void_reason,
                "notes": r.notes,
                "files": files.get(r.id, 0),
            }
        )
    return out


async def rows(
    session: AsyncSession,
    staff: Staff,
    f: dict[str, Any],
    *,
    limit: int | None = 200,
    offset: int = 0,
) -> tuple[int, list[dict[str, Any]], dict[str, Any]]:
    total = int(
        await session.scalar(
            select(func.count()).select_from(_filters(select(ProviderFee.id), f).subquery())
        )
        or 0
    )
    q = _filters(select(ProviderFee), f).order_by(
        ProviderFee.fee_date.desc(), ProviderFee.ref.desc()
    )
    if limit is not None:
        q = q.limit(limit).offset(offset)
    found = list(await session.scalars(q))
    cost, no_rate, est = (
        await session.execute(
            _filters(
                select(
                    func.coalesce(func.sum(signed_usd()), 0),
                    func.count().filter(ProviderFee.total_usd.is_(None)),
                    func.count().filter(ProviderFee.estimated),
                ),
                f,
            )
        )
    ).one()
    return (
        total,
        await _shape(session, staff, found),
        {
            "currency": "USD",
            "cost_usd": str(decimal.Decimal(cost).quantize(CENT)),
            "without_rate": int(no_rate),
            "estimated": int(est),
        },
    )


async def listing(
    session: AsyncSession, staff: Staff, f: dict[str, Any], limit: int, offset: int
) -> dict[str, Any]:
    staff.require(AREA)
    count, out, totals = await rows(
        session, staff, f, limit=min(max(limit, 1), 500), offset=max(offset, 0)
    )
    return {"total": count, "rows": out, "totals": totals}


async def fee(session: AsyncSession, staff: Staff, fee_id: Any) -> dict[str, Any]:
    staff.require(AREA)
    f = await session.get(ProviderFee, as_uuid(fee_id, "Fee"))
    if f is None:
        raise AppError("CC_NOT_FOUND", "Fee not found.", status_code=404)
    await session.refresh(f)
    d = (await _shape(session, staff, [f]))[0]
    d["files"] = await rec_files.files_of(session, staff, "fee", f.id)
    d["history"] = await rec_expenses.history(session, "cc_fee", f.id)
    d["may"] = {
        "edit": staff.can_act(AREA) and not f.void_reason,
        "void": staff.can_act(AREA) and not f.void_reason and f.expense_id is None,
        "upload": staff.can_act(AREA),
    }
    return d


# --- posting to an expense (EXP-LINK) -------------------------------------------------------- #
async def post_to_expense(
    session: AsyncSession, staff: Staff, body: dict[str, Any], ip: str | None
) -> dict[str, Any]:
    """Make ONE draft expense of the chosen fees (one provider, one currency, none posted or
    voided), borne by the platform; each fee then points to it."""
    staff.require(AREA, act=True)
    ids = [as_uuid(i, "Fee") for i in (body.get("fee_ids") or [])]
    if not ids or len(ids) > 500:
        raise AppError("CC_MISSING", "Pick the fees to post (at most 500).", status_code=422)
    fees = list(
        await session.scalars(select(ProviderFee).where(ProviderFee.id.in_(ids)).with_for_update())
    )
    if len(fees) != len(set(ids)):
        raise AppError("CC_NOT_FOUND", "Fee not found.", status_code=404)
    if any(f.expense_id for f in fees) or any(f.void_reason for f in fees):
        raise AppError(
            "CC_FEE_POSTED", "A chosen fee is already posted or voided.", status_code=409
        )
    if len({f.provider_id for f in fees}) != 1 or len({f.currency for f in fees}) != 1:
        raise AppError(
            "CC_FEE_MIXED",
            "Post the fees of one provider in one currency together.",
            status_code=422,
        )
    if any(f.borne_by != "platform" for f in fees):
        raise AppError(
            "CC_FEE_NOT_OURS", "Only fees the platform bears become its expense.", status_code=422
        )
    sign = {"refund": -1, "reversal": -1}
    amount = sum((decimal.Decimal(f.amount) * sign.get(f.kind, 1) for f in fees), ZERO)
    tax = sum((decimal.Decimal(f.tax) * sign.get(f.kind, 1) for f in fees), ZERO)
    if amount + tax <= 0 or amount < 0 or tax < 0:
        raise AppError(
            "CC_FEE_NOTHING", "The chosen fees add up to nothing to pay.", status_code=422
        )
    prov = await session.get(Provider, fees[0].provider_id)
    first, last = min(f.fee_date for f in fees), max(f.fee_date for f in fees)
    rate_from = next(
        (
            f
            for f in sorted(fees, key=lambda x: x.fee_date, reverse=True)
            if f.fx_rate is not None and f.currency != "USD"
        ),
        None,
    )
    cat = await session.scalar(
        select(CcList.id).where(CcList.kind == "expense_category", CcList.key == "provider_fees")
    )
    e = await rec_expenses.create(
        session,
        staff,
        {
            "expense_date": last.isoformat(),
            "description": text(body.get("description"), 1000)
            or f"{prov.name if prov else 'Provider'} fees {first.isoformat()} "
            f"to {last.isoformat()} ({len(fees)})",
            "category_id": str(cat) if cat else None,
            "provider_id": fees[0].provider_id,
            "beneficiary": prov.name if prov else None,
            "platform_id": body.get("platform_id")
            or fees[0].platform_id
            or (prov.platform_id if prov else None),
            "entity_id": body.get("entity_id")
            or fees[0].entity_id
            or (prov.entity_id if prov else None),
            "currency": fees[0].currency,
            "amount": str(amount),
            "tax": str(tax),
            "due_date": body.get("due_date"),
            "fx_rate": str(rate_from.fx_rate) if rate_from else None,
            "fx_date": iso(rate_from.fx_date) if rate_from else None,
            "notes": "Posted from the provider fees: " + ", ".join(sorted(f.ref for f in fees)),
        },
        ip,
        source="fee",
    )
    for f in fees:
        f.expense_id = e.id
        f.updated_at = dt.datetime.now(dt.UTC)
    await session.flush()
    await write_audit(
        session,
        action="cc.fees_posted",
        entity_type="cc_expense",
        entity_id=str(e.id),
        actor_id=staff.user_id,
        after={
            "fees": sorted(f.ref for f in fees),
            "amount": str(amount),
            "tax": str(tax),
            "currency": e.currency,
        },
        ip=ip,
    )
    return await rec_expenses.expense(session, staff, e.id)


# --- import from a file (FEE-5) -------------------------------------------------------------- #
TEMPLATE = [
    "provider",
    "service",
    "kind",
    "fee_date",
    "currency",
    "amount",
    "tax",
    "gross_amount",
    "net_amount",
    "reference",
    "operation_ref",
    "invoice_date",
    "due_date",
    "paid_date",
    "payment_status",
    "borne_by",
    "notes",
]


def template_csv() -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(TEMPLATE)
    w.writerow(
        [
            "PayPal",
            "Payments",
            "fee",
            "2026-12-01",
            "USD",
            "3.20",
            "0",
            "100.00",
            "96.80",
            "PP-TX-0001",
            "",
            "",
            "",
            "2026-12-01",
            "deducted",
            "platform",
            "",
        ]
    )
    return ("﻿" + buf.getvalue()).encode("utf-8")


def _read_table(filename: str, data: bytes) -> list[dict[str, str]]:
    name = (filename or "").lower()
    if name.endswith(".xlsx"):
        import openpyxl

        try:
            wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        except Exception:  # noqa: BLE001 — any unreadable workbook
            raise AppError(
                "CC_BAD_FILE", "The Excel file could not be read.", status_code=422
            ) from None
        ws = wb.worksheets[0]
        it = ws.iter_rows(values_only=True)
        head = [str(h or "").strip().lower() for h in next(it, [])]
        out = []
        for row in it:
            if row is None or all(v in (None, "") for v in row):
                continue
            out.append(
                {
                    head[i]: (
                        ""
                        if v is None
                        else (
                            v.date().isoformat()
                            if isinstance(v, dt.datetime)
                            else v.isoformat()
                            if isinstance(v, dt.date)
                            else str(v)
                        )
                    )
                    for i, v in enumerate(row)
                    if i < len(head)
                }
            )
        return out
    if name.endswith(".csv"):
        try:
            textual = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise AppError("CC_BAD_FILE", "Save the CSV as UTF-8.", status_code=422) from None
        reader = csv.DictReader(io.StringIO(textual))
        return [
            {(k or "").strip().lower(): (v or "").strip() for k, v in r.items()}
            for r in reader
            if any((v or "").strip() for v in r.values())
        ]
    raise AppError("CC_BAD_FILE", "Upload the template as CSV or Excel (.xlsx).", status_code=415)


async def import_file(
    session: AsyncSession, staff: Staff, filename: str, data: bytes, *, commit: bool, ip: str | None
) -> dict[str, Any]:
    """Read fees from a file on the template. ``commit=False`` shows what would happen (each row:
    new, already recorded, or its error); ``commit=True`` records the new rows and nothing else."""
    staff.require(AREA, act=True)
    if len(data) > 5 * 1024 * 1024:
        raise AppError("FILE_TOO_LARGE", "The file is larger than 5 MB.", status_code=413)
    table = _read_table(filename, data)
    if len(table) > 5000:
        raise AppError("CC_TOO_MANY", "At most 5,000 rows a file.", status_code=422)
    missing = [
        c for c in ("provider", "fee_date", "amount", "reference") if table and c not in table[0]
    ]
    if missing:
        raise AppError(
            "CC_BAD_FILE",
            f"The file has no {missing[0]} column (use the template).",
            status_code=422,
        )
    provs = {p.name.lower(): p for p in await session.scalars(select(Provider))}
    seen: set[tuple[uuid.UUID, str]] = set()
    results = []
    added = 0
    for n, row in enumerate(table, start=2):
        prov = provs.get((row.get("provider") or "").strip().lower())
        ref = (row.get("reference") or "").strip()
        res: dict[str, Any] = {
            "row": n,
            "provider": row.get("provider"),
            "reference": ref,
            "amount": row.get("amount"),
        }
        try:
            if prov is None:
                raise AppError("CC_BAD_FILE", "Unknown provider: add it first.", status_code=422)
            if not ref:
                raise AppError("CC_BAD_FILE", "Each row needs its reference.", status_code=422)
            if (prov.id, ref) in seen or await session.scalar(
                select(ProviderFee.id).where(
                    ProviderFee.provider_id == prov.id, ProviderFee.source_ref == ref
                )
            ):
                res["result"] = "already_recorded"
                results.append(res)
                continue
            seen.add((prov.id, ref))
            f = ProviderFee(
                source="file",
                source_ref=ref,
                provider_id=prov.id,
                currency="USD",
                tax=ZERO,
                kind="fee",
                borne_by="platform",
                payment_status="unpaid",
                created_by=staff.user_id,
                platform_id=prov.platform_id,
                entity_id=prov.entity_id,
            )
            body = {
                k: row.get(k)
                for k in (
                    "service",
                    "fee_date",
                    "currency",
                    "tax",
                    "gross_amount",
                    "net_amount",
                    "operation_ref",
                    "invoice_date",
                    "due_date",
                    "paid_date",
                    "notes",
                )
                if row.get(k) not in (None, "")
            }
            body["kind"] = row.get("kind") or "fee"
            body["amount"] = row.get("amount")
            if row.get("payment_status"):
                body["payment_status"] = row["payment_status"]
            if row.get("borne_by"):
                body["borne_by"] = row["borne_by"]
            async with session.begin_nested() as sp:
                await _apply(session, f, body, posted=False)
                if not commit:
                    await sp.rollback()
                    res["result"] = "new"
                    res["total_usd"] = iso(f.total_usd)
                    results.append(res)
                    continue
            if not await _insert(session, f):
                res["result"] = "already_recorded"
            else:
                res["result"] = "added"
                res["ref"] = f.ref
                added += 1
        except AppError as e:
            res["result"] = "error"
            res["error"] = e.message
        results.append(res)
    summary = {
        k: sum(1 for r in results if r["result"] == k)
        for k in ("new", "added", "already_recorded", "error")
    }
    if commit:
        await write_audit(
            session,
            action="cc.fees_imported",
            entity_type="cc_fee",
            actor_id=staff.user_id,
            after={"file": filename, **summary},
            ip=ip,
        )
    return {"committed": commit, "summary": summary, "rows": results[:1000]}


# --- Stripe (FEE-5: read from the provider) -------------------------------------------------- #
async def _stripe_page(params: dict[str, Any]) -> dict[str, Any]:
    """One page of Stripe balance transactions (the charge and its payment intent expanded)."""
    key = get_settings().stripe_secret_key
    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.get(
            "https://api.stripe.com/v1/balance_transactions",
            params=[
                *params.items(),
                ("expand[]", "data.source"),
                ("expand[]", "data.source.payment_intent"),
            ],
            auth=(key, ""),
        )
    if resp.status_code != 200:
        raise AppError(
            "STRIPE_REFUSED",
            "Stripe refused the request for its balance transactions.",
            status_code=502,
            details={"status": resp.status_code},
        )
    return resp.json()


def _stripe_kind(bt: dict[str, Any]) -> str | None:
    t = bt.get("type")
    if t in ("charge", "payment"):
        return "fee"
    if t in ("refund", "payment_refund"):
        return "refund"
    if t in ("adjustment", "payment_failure_refund", "dispute"):
        return "adjustment"
    if t in ("stripe_fee", "application_fee", "tax_fee"):
        return "fee"
    return "fee" if bt.get("fee") else None


async def import_stripe(
    session: AsyncSession, staff: Staff, body: dict[str, Any], ip: str | None
) -> dict[str, Any]:
    """Read Stripe's balance transactions since a date and record each fee once (its balance
    transaction id is the reference): gross, fee, net, the payment it belongs to."""
    staff.require(AREA, act=True)
    if not get_settings().stripe_secret_key:
        raise AppError(
            "PAYMENTS_NOT_CONFIGURED", "Stripe is not configured on this server.", status_code=503
        )
    prov = await rec_providers.by_name(session, "Stripe")
    if prov is None:
        raise AppError("CC_NOT_FOUND", "There is no provider named Stripe.", status_code=404)
    since = day(body.get("since"), "From") or (today() - dt.timedelta(days=30))
    params: dict[str, Any] = {
        "limit": 100,
        "created[gte]": int(dt.datetime.combine(since, dt.time(), dt.UTC).timestamp()),
    }
    added = known = skipped = 0
    pages = 0
    while pages < 50:
        pages += 1
        page = await _stripe_page(params)
        data = page.get("data") or []
        for bt in data:
            kind = _stripe_kind(bt)
            fee_minor = int(bt.get("fee") or 0)
            if bt.get("type") == "stripe_fee":
                fee_minor = -int(bt.get("amount") or 0)
            if kind is None or fee_minor == 0:
                skipped += 1
                continue
            if await session.scalar(
                select(ProviderFee.id).where(
                    ProviderFee.provider_id == prov.id, ProviderFee.source_ref == bt["id"]
                )
            ):
                known += 1
                continue
            cur = str(bt.get("currency") or "usd").upper()
            tax_minor = sum(
                int(d.get("amount") or 0)
                for d in (bt.get("fee_details") or [])
                if d.get("type") == "tax"
            )
            src = bt.get("source") if isinstance(bt.get("source"), dict) else {}
            pi = src.get("payment_intent") if isinstance(src.get("payment_intent"), dict) else {}
            pay_id = (
                as_uuid(
                    (pi.get("metadata") or {}).get("payment_id")
                    or (src.get("metadata") or {}).get("payment_id"),
                    "Payment",
                )
                if (pi or src)
                else None
            )
            if pay_id is not None and await session.get(Payment, pay_id) is None:
                pay_id = None
            on = dt.datetime.fromtimestamp(int(bt.get("created") or 0), dt.UTC).date()
            amount = (
                decimal.Decimal(
                    abs(fee_minor) - tax_minor if kind != "adjustment" else fee_minor - tax_minor
                )
                / 100
            )
            f = ProviderFee(
                source="stripe",
                source_ref=bt["id"],
                provider_id=prov.id,
                currency=cur,
                tax=ZERO,
                kind=kind,
                borne_by="platform",
                payment_status="deducted",
                created_by=staff.user_id,
                platform_id=prov.platform_id,
                entity_id=prov.entity_id,
                service=str(bt.get("type") or ""),
            )
            await _apply(
                session,
                f,
                {
                    "fee_date": on.isoformat(),
                    "paid_date": on.isoformat(),
                    "amount": str(amount),
                    "tax": str(decimal.Decimal(tax_minor) / 100),
                    "gross_amount": str(decimal.Decimal(int(bt.get("amount") or 0)) / 100)
                    if bt.get("type") != "stripe_fee"
                    else None,
                    "net_amount": str(decimal.Decimal(int(bt.get("net") or 0)) / 100)
                    if bt.get("type") != "stripe_fee"
                    else None,
                    "operation_ref": src.get("id")
                    or (bt.get("source") if isinstance(bt.get("source"), str) else None),
                    "payment_id": str(pay_id) if pay_id else None,
                },
                posted=False,
            )
            if await _insert(session, f):
                added += 1
            else:
                known += 1
        if not page.get("has_more") or not data:
            break
        params["starting_after"] = data[-1]["id"]
    await write_audit(
        session,
        action="cc.fees_imported",
        entity_type="cc_fee",
        actor_id=staff.user_id,
        after={
            "source": "stripe",
            "since": since.isoformat(),
            "added": added,
            "already_recorded": known,
            "no_fee": skipped,
        },
        ip=ip,
    )
    return {"added": added, "already_recorded": known, "no_fee": skipped}


# --- estimates from our own records ---------------------------------------------------------- #
async def estimate_nowpayments(
    session: AsyncSession, staff: Staff, body: dict[str, Any], ip: str | None
) -> dict[str, Any]:
    """Each crypto payment that went through in the period x the agreed transaction rate: an
    estimated fee per payment (its reference: the payment), until the provider's statement is
    entered."""
    staff.require(AREA, act=True)
    prov = await rec_providers.by_name(session, "NOWPayments")
    if prov is None:
        raise AppError("CC_NOT_FOUND", "There is no provider named NOWPayments.", status_code=404)
    start = day(body.get("start"), "From") or (today().replace(day=1))
    end = day(body.get("end"), "To") or today()
    pays = list(
        await session.scalars(
            select(Payment).where(
                Payment.provider == "nowpayments",
                Payment.status == "succeeded",
                func.date(Payment.created_at) >= start,
                func.date(Payment.created_at) <= end,
            )
        )
    )
    added = known = no_rate = 0
    for p in pays:
        on = p.created_at.date()
        rate = await rec_providers.rate_on(session, prov.id, "transaction", on)
        if rate is None:
            no_rate += 1
            continue
        if await session.scalar(
            select(ProviderFee.id).where(
                ProviderFee.provider_id == prov.id, ProviderFee.source_ref == f"np-{p.id}"
            )
        ):
            known += 1
            continue
        base = decimal.Decimal(p.amount_captured if p.amount_captured is not None else p.amount)
        fee_amt = (base * (rate.percent or 0) / 100 + decimal.Decimal(rate.price)).quantize(CENT)
        f = ProviderFee(
            source="nowpayments",
            source_ref=f"np-{p.id}",
            provider_id=prov.id,
            currency="USD",
            tax=ZERO,
            kind="fee",
            basis="transaction",
            borne_by="platform",
            payment_status="deducted",
            created_by=staff.user_id,
            platform_id=prov.platform_id,
            entity_id=prov.entity_id,
            service=rate.service,
            estimated=True,
        )
        await _apply(
            session,
            f,
            {
                "fee_date": on.isoformat(),
                "paid_date": on.isoformat(),
                "amount": str(fee_amt),
                "gross_amount": str(base),
                "operation_ref": p.provider_payment_id,
                "payment_id": str(p.id),
                "currency": rate.currency if rate.currency == p.currency else "USD",
            },
            posted=False,
        )
        if await _insert(session, f):
            added += 1
        else:
            known += 1
    await write_audit(
        session,
        action="cc.fees_estimated",
        entity_type="cc_fee",
        actor_id=staff.user_id,
        after={
            "provider": "NOWPayments",
            "start": start.isoformat(),
            "end": end.isoformat(),
            "added": added,
            "already_recorded": known,
            "without_rate": no_rate,
        },
        ip=ip,
    )
    return {
        "added": added,
        "already_recorded": known,
        "without_rate": no_rate,
        "payments": len(pays),
    }


async def estimate_sumsub(
    session: AsyncSession, staff: Staff, body: dict[str, Any], ip: str | None
) -> dict[str, Any]:
    """A month's verifications (applicants Sumsub reviewed that month, each once) x the agreed
    price per verification: one estimated fee for the month, updated while it stays an estimate,
    left alone once the invoice is entered or it is posted."""
    staff.require(AREA, act=True)
    prov = await rec_providers.by_name(session, "Sumsub")
    if prov is None:
        raise AppError("CC_NOT_FOUND", "There is no provider named Sumsub.", status_code=404)
    month = str(body.get("month") or "")[:7] or (
        today().replace(day=1) - dt.timedelta(days=1)
    ).strftime("%Y-%m")
    try:
        first = dt.date.fromisoformat(month + "-01")
    except ValueError:
        raise AppError("CC_BAD_DATE", "Month is YYYY-MM.", status_code=422) from None
    last = (first.replace(day=28) + dt.timedelta(days=4)).replace(day=1) - dt.timedelta(days=1)
    if first > today():
        raise AppError("CC_BAD_DATE", "That month has not started.", status_code=422)
    count = int(
        await session.scalar(
            select(func.count(func.distinct(KycWebhookEvent.applicant_id))).where(
                KycWebhookEvent.type == "applicantReviewed",
                func.date(KycWebhookEvent.created_at) >= first,
                func.date(KycWebhookEvent.created_at) <= last,
            )
        )
        or 0
    )
    rate = await rec_providers.rate_on(session, prov.id, "verification", min(last, today()))
    if rate is None:
        raise AppError(
            "CC_NO_RATE",
            "Sumsub has no price per verification for that month. Add it on the provider first.",
            status_code=409,
        )
    amount = (decimal.Decimal(count) * decimal.Decimal(rate.price)).quantize(CENT)
    ref = f"sumsub-{month}"
    f = (
        await session.scalars(
            select(ProviderFee)
            .where(ProviderFee.provider_id == prov.id, ProviderFee.source_ref == ref)
            .with_for_update()
        )
    ).first()
    if f is not None and (not f.estimated or f.expense_id is not None or f.void_reason):
        return {"month": month, "verifications": count, "result": "kept", "fee": f.ref}
    new = f is None
    if new:
        f = ProviderFee(
            source="sumsub_estimate",
            source_ref=ref,
            provider_id=prov.id,
            currency=rate.currency,
            tax=ZERO,
            kind="fee",
            basis="verification",
            borne_by="platform",
            payment_status="unpaid",
            created_by=staff.user_id,
            platform_id=prov.platform_id,
            entity_id=prov.entity_id,
            service=rate.service,
            estimated=True,
        )
    before = None if new else _snapshot(f)
    await _apply(
        session,
        f,
        {
            "fee_date": last.isoformat(),
            "period_start": first.isoformat(),
            "period_end": last.isoformat(),
            "amount": str(amount),
            "notes": (
                f"{count} verifications x {rate.price} {rate.currency} "
                "(estimate until the invoice)."
            ),
        },
        posted=False,
    )
    if new:
        await _insert(session, f)
    else:
        await session.flush()
    await write_audit(
        session,
        action="cc.fees_estimated",
        entity_type="cc_fee",
        entity_id=str(f.id),
        actor_id=staff.user_id,
        before=before,
        after={"provider": "Sumsub", "month": month, "verifications": count, "amount": str(amount)},
        ip=ip,
    )
    return {
        "month": month,
        "verifications": count,
        "amount": str(amount),
        "currency": f.currency,
        "result": "added" if new else "updated",
        "fee": f.ref,
    }


# --- cost against revenue (FEE-7) ------------------------------------------------------------ #
async def cost_report(session: AsyncSession, staff: Staff, f: dict[str, Any]) -> dict[str, Any]:
    """Per provider and service: the cost in USD in the period (fees less refunds and reversals,
    voided ones left out) and, per provider, the platform revenue of the lines it serves in the
    same period, and what is left."""
    from sqlalchemy import text as sql

    from app.services.control.money import _real_line

    staff.require(AREA)
    start, end = day(f.get("start"), "From"), day(f.get("end"), "To")
    q = _filters(
        select(
            ProviderFee.provider_id,
            ProviderFee.service,
            func.coalesce(func.sum(signed_usd()), 0),
            func.count(),
            func.count().filter(ProviderFee.total_usd.is_(None)),
            func.count().filter(ProviderFee.estimated),
        ).group_by(ProviderFee.provider_id, ProviderFee.service),
        {**f, "void": None},
    )
    found = (await session.execute(q)).all()
    provs = {p.id: p for p in await session.scalars(select(Provider))}
    by_prov: dict[uuid.UUID, dict[str, Any]] = {}
    for pid, service, cost, n, no_rate, est in found:
        g = by_prov.setdefault(
            pid,
            {
                "provider": {"id": str(pid), "name": provs[pid].name if pid in provs else None},
                "services": [],
                "cost_usd": ZERO,
                "fees": 0,
                "without_rate": 0,
                "estimated": 0,
            },
        )
        g["services"].append(
            {
                "service": service,
                "cost_usd": str(decimal.Decimal(cost).quantize(CENT)),
                "fees": int(n),
            }
        )
        g["cost_usd"] += decimal.Decimal(cost)
        g["fees"] += int(n)
        g["without_rate"] += int(no_rate)
        g["estimated"] += int(est)
    plat = as_uuid(f.get("platform"), "Platform") if f.get("platform") else None
    plat_key = None
    if plat is not None:
        lists = await names(session, {plat})
        plat_key = "propshare" if lists.get(plat, {}).get("name") == "PropShare" else "other"
    out = []
    for pid, g in by_prov.items():
        kinds = provs[pid].revenue_kinds if pid in provs else []
        revenue = ZERO
        if kinds and plat_key in (None, "propshare"):
            cond = ["e.fee_kind = ANY(:kinds)", _real_line(False)]
            params: dict[str, Any] = {"kinds": list(kinds)}
            if start:
                cond.append("e.occurred_at >= :start")
                params["start"] = dt.datetime.combine(start, dt.time(), dt.UTC)
            if end:
                cond.append("e.occurred_at < :end")
                params["end"] = dt.datetime.combine(end + dt.timedelta(days=1), dt.time(), dt.UTC)
            revenue = decimal.Decimal(
                await session.scalar(
                    sql(
                        "SELECT coalesce(sum(amount), 0) FROM platform_revenue_entries e WHERE "
                        + " AND ".join(cond)
                    ),
                    params,
                )
                or 0
            )
        out.append(
            {
                **g,
                "cost_usd": str(g["cost_usd"].quantize(CENT)),
                "revenue_kinds": kinds,
                "revenue_usd": str(revenue.quantize(CENT)),
                "margin_usd": str((revenue - g["cost_usd"]).quantize(CENT)),
            }
        )
    out.sort(key=lambda g: decimal.Decimal(g["cost_usd"]), reverse=True)
    return {
        "currency": "USD",
        "providers": out,
        "note": (
            "Revenue is the platform's fee lines each provider serves (set on the provider); "
            "BRX revenue is not in this platform."
        ),
    }


# --- downloads ------------------------------------------------------------------------------- #
HEADER = [
    "Reference",
    "Provider",
    "Service",
    "Kind",
    "Charged",
    "Platform",
    "Legal entity",
    "Fee date",
    "Invoice date",
    "Due date",
    "Paid on",
    "Payment state",
    "Currency",
    "Fee",
    "Tax",
    "Total",
    "Rate to USD",
    "Rate date",
    "Total (USD)",
    "Cost (USD)",
    "Gross amount",
    "Net received",
    "Borne by",
    "Operation reference",
    "Investor",
    "Property",
    "Source",
    "Source reference",
    "Estimated",
    "Expense",
    "Voided",
    "Documents",
]


def csv_rows(found: list[dict[str, Any]]) -> list[list[Any]]:
    def nm(x: Any) -> Any:
        return x.get("name") if isinstance(x, dict) else x

    return [
        [
            r["ref"],
            r["provider"]["name"],
            r["service"],
            r["kind"],
            r["basis"],
            nm(r["platform"]),
            nm(r["entity"]),
            r["fee_date"],
            r["invoice_date"],
            r["due_date"],
            r["paid_date"],
            r["payment_status"],
            r["currency"],
            r["amount"],
            r["tax"],
            r["total"],
            r["fx_rate"],
            r["fx_date"],
            r["total_usd"],
            r["cost_usd"],
            r["gross_amount"],
            r["net_amount"],
            r["borne_by"],
            r["operation_ref"],
            (r["investor"] or {}).get("email"),
            (r["property"] or {}).get("title"),
            r["source"],
            r["source_ref"],
            "yes" if r["estimated"] else "no",
            (r["expense"] or {}).get("ref"),
            r["void_reason"],
            r["files"],
        ]
        for r in found
    ]


async def export_list(
    session: AsyncSession, staff: Staff, f: dict[str, Any], ip: str | None
) -> tuple[bytes, str]:
    from app.services.control.export import check_size, csv_download

    staff.require(AREA)
    staff.require_export(AREA)
    count, _r, _t = await rows(session, staff, f, limit=1)
    check_size(count)
    _n, found, _t = await rows(session, staff, f, limit=None)
    return await csv_download(
        session,
        staff,
        list_key="records_fees",
        title="Service provider fees",
        entity_type="cc_fee",
        filters_text=rec_expenses.filters_text(f),
        header=HEADER,
        rows=csv_rows(found),
        ip=ip,
    )


COST_HEADER = [
    "Provider",
    "Service",
    "Fees",
    "Cost (USD)",
    "Revenue lines",
    "Revenue (USD)",
    "Revenue less cost (USD)",
]


async def export_costs(
    session: AsyncSession, staff: Staff, f: dict[str, Any], ip: str | None
) -> tuple[bytes, str]:
    from app.services.control.export import csv_download

    staff.require_export(AREA)
    data = await cost_report(session, staff, f)
    out = []
    for g in data["providers"]:
        out.append(
            [
                g["provider"]["name"],
                "All services",
                g["fees"],
                g["cost_usd"],
                " ".join(g["revenue_kinds"]),
                g["revenue_usd"],
                g["margin_usd"],
            ]
        )
        for s in g["services"]:
            out.append(
                [
                    g["provider"]["name"],
                    s["service"] or "Not set",
                    s["fees"],
                    s["cost_usd"],
                    "",
                    "",
                    "",
                ]
            )
    return await csv_download(
        session,
        staff,
        list_key="records_fee_costs",
        title="Cost of service against its revenue",
        entity_type="cc_fee",
        filters_text=rec_expenses.filters_text(f),
        header=COST_HEADER,
        rows=out,
        ip=ip,
    )
