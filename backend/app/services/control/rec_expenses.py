"""The expense register (client letter 2026-12-15, R1: EXP-1 … EXP-9, EXP-LINK).

An expense (EXP-) goes draft -> in review -> approved -> partly paid -> paid; it can be rejected
(in review) or cancelled (before any payment) with the reason, and a rejected one goes back to
draft to be put right (EXP-3).

* Approving needs the costs area's approve right and a total (in USD, at the rate on the record)
  within the role's limit; when entry and approval are kept apart (the setting, on by default) the
  person who entered or submitted it does not approve it (EXP-7).
* A payment (part or whole) is recorded against an approved expense, never more than what is left;
  its proof is a document attached to it (EXP-2, EXP-8).
* A shared expense is split over platforms / entities; the parts must add up to the total before it
  is submitted (EXP-6). A recurring expense is a template that makes a new draft on each due date.
* After approval a change is a correction with its reason; a change to the amount, tax or currency
  sends it back to review (EXP-8). Every change, approval and payment is in the audit log, shown on
  the expense's file as its history.
* A provider fee or a renewal invoice posted here points to its expense, so it is counted once
  (EXP-LINK). Due and paid dates are separate (the expense's due date; each payment's date).
"""

from __future__ import annotations

import calendar
import datetime as dt
import decimal
import uuid
from typing import Any

from sqlalchemy import Select, and_, case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import write_audit
from app.core.errors import AppError
from app.models import (
    AuditLog,
    Expense,
    ExpenseAllocation,
    ExpensePayment,
    ExpenseTemplate,
    Provider,
    ProviderFee,
    TechRenewal,
)
from app.models.identity import User
from app.services.control import rec_files
from app.services.control.access import BANK, Staff
from app.services.control.rec_common import (
    CENT,
    as_uuid,
    choice,
    convert,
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
    required,
    setting,
    text,
    today,
    users,
)

AREA = "costs"
STATES = ("draft", "in_review", "approved", "partly_paid", "paid", "rejected", "cancelled")
COUNTED = ("approved", "partly_paid", "paid")  # due: approved and after
OPEN = ("draft", "in_review")
EVERY = ("month", "quarter", "year")
ZERO = decimal.Decimal("0.00")

# the fields a form may set, and what changes after approval send it back to review
_FIELDS = (
    "expense_date",
    "description",
    "category_id",
    "beneficiary",
    "provider_id",
    "requested_by",
    "platform_id",
    "entity_id",
    "department_id",
    "property_id",
    "project",
    "currency",
    "amount",
    "tax",
    "fx_rate",
    "fx_date",
    "due_date",
    "allocation_basis",
    "notes",
)
_MONEY_FIELDS = {"currency", "amount", "tax", "fx_rate", "fx_date"}


def _snapshot(e: Expense) -> dict[str, Any]:
    return {
        f: iso(getattr(e, f)) for f in (*_FIELDS, "total", "total_usd", "status", "status_reason")
    }


async def _lock(session: AsyncSession, expense_id: Any) -> Expense:
    eid = as_uuid(expense_id, "Expense")
    e = (
        await session.execute(select(Expense).where(Expense.id == eid).with_for_update())
    ).scalar_one_or_none()
    if e is None:
        raise AppError("CC_NOT_FOUND", "Expense not found.", status_code=404)
    return e


async def _paid(session: AsyncSession, expense_id: uuid.UUID) -> decimal.Decimal:
    v = await session.scalar(
        select(func.coalesce(func.sum(ExpensePayment.amount), 0)).where(
            ExpensePayment.expense_id == expense_id
        )
    )
    return decimal.Decimal(v or 0).quantize(CENT)


def usd(amount: decimal.Decimal | None, rate: decimal.Decimal | None) -> decimal.Decimal | None:
    if amount is None or rate is None:
        return None
    return (decimal.Decimal(amount) * rate).quantize(CENT, rounding=decimal.ROUND_HALF_UP)


async def _provider(session: AsyncSession, value: Any) -> uuid.UUID | None:
    pid = as_uuid(value, "Provider")
    if pid is None:
        return None
    if await session.get(Provider, pid) is None:
        raise AppError("CC_NOT_FOUND", "Provider not found.", status_code=404)
    return pid


async def _apply(session: AsyncSession, e: Expense, body: dict[str, Any]) -> None:
    """Set the fields the form sent, checked."""
    old_currency, old_date = e.currency, e.expense_date
    if "expense_date" in body:
        e.expense_date = day(body.get("expense_date"), "Expense date", allow_none=False)  # type: ignore[assignment]
    if "description" in body:
        e.description = required(body.get("description"), "Description", 1000)
    for f, kind, what in (
        ("category_id", "expense_category", "Category"),
        ("platform_id", "platform", "Platform"),
        ("entity_id", "entity", "Legal entity"),
        ("department_id", "department", "Department"),
    ):
        if f in body:
            setattr(e, f, await list_id(session, kind, body.get(f), what, keep=getattr(e, f)))
    for f in ("beneficiary", "requested_by", "project"):
        if f in body:
            setattr(e, f, text(body.get(f), 300))
    if "provider_id" in body:
        e.provider_id = await _provider(session, body.get("provider_id"))
    if "property_id" in body:
        e.property_id = await property_ref(session, body.get("property_id"))
    if "currency" in body:
        e.currency = currency(body.get("currency"))
    if "amount" in body:
        e.amount = money(body.get("amount"), "Amount")  # type: ignore[assignment]
    if "tax" in body:
        e.tax = money(body.get("tax") or "0", "Tax")  # type: ignore[assignment]
    if "due_date" in body:
        e.due_date = day(body.get("due_date"), "Due date")
    if "allocation_basis" in body:
        e.allocation_basis = text(body.get("allocation_basis"), 500)
    if "notes" in body:
        e.notes = text(body.get("notes"), 4000)
    if e.amount is None:
        raise AppError(
            "CC_MISSING", "Amount is required.", status_code=422, details={"field": "Amount"}
        )
    e.tax = e.tax if e.tax is not None else ZERO
    e.total = (decimal.Decimal(e.amount) + decimal.Decimal(e.tax)).quantize(CENT)
    await reconvert(session, e, e.expense_date, body, old_currency, old_date)


async def reconvert(
    session: AsyncSession,
    r: Any,
    on: dt.date,
    body: dict[str, Any],
    old_currency: str | None,
    old_date: dt.date | None,
) -> None:
    """The record's rate: one given on the form (with its date); else the kept rate for its day
    when the currency or the day changed (or it has none yet); else the same rate on the new
    total."""
    if body.get("fx_rate") not in (None, ""):
        await convert(session, r, on, rate=body["fx_rate"], rate_date=body.get("fx_date"))
    elif "fx_rate" in body or r.fx_rate is None or r.currency != old_currency or on != old_date:
        await convert(session, r, on)
    else:
        r.total_usd = usd(r.total, r.fx_rate)


async def create(
    session: AsyncSession,
    staff: Staff,
    body: dict[str, Any],
    ip: str | None,
    *,
    source: str = "manual",
    source_id: uuid.UUID | None = None,
    template_id: uuid.UUID | None = None,
    actor: uuid.UUID | None = None,
) -> Expense:
    if actor is None:
        staff.require(AREA, act=True)
    e = Expense(
        status="draft",
        source=source,
        source_id=source_id,
        template_id=template_id,
        created_by=actor or staff.user_id,
        currency="USD",
        tax=ZERO,
    )
    body = {"expense_date": body.get("expense_date") or today().isoformat(), **body}
    await _apply(session, e, body)
    session.add(e)
    await session.flush()
    await write_audit(
        session,
        action="cc.expense_created",
        entity_type="cc_expense",
        entity_id=str(e.id),
        actor_id=actor or staff.user_id,
        after={**_snapshot(e), "ref": e.ref, "source": source},
        ip=ip,
    )
    return e


async def create_view(
    session: AsyncSession, staff: Staff, body: dict[str, Any], ip: str | None
) -> dict[str, Any]:
    e = await create(session, staff, body, ip)
    if body.get("allocations"):
        await _set_allocations(session, e, body.get("allocations"))
    return await expense(session, staff, e.id)


async def update(
    session: AsyncSession, staff: Staff, expense_id: Any, body: dict[str, Any], ip: str | None
) -> dict[str, Any]:
    """Edit an expense. Draft / in review: freely. Approved, part or wholly paid: a correction,
    with its reason; a change of amount, tax, currency or rate sends it back to review."""
    staff.require(AREA, act=True)
    e = await _lock(session, expense_id)
    if e.status in ("rejected", "cancelled"):
        raise AppError(
            "CC_EXPENSE_CLOSED",
            "A rejected or cancelled expense is not edited. Return a rejected one to draft first.",
            status_code=409,
        )
    fields = {k: v for k, v in body.items() if k in _FIELDS}
    before = _snapshot(e)
    correcting = e.status in COUNTED
    reason = text(body.get("reason"), 1000)
    if correcting and not reason:
        raise AppError(
            "CC_MISSING",
            "Say why the approved expense is corrected.",
            status_code=422,
            details={"field": "Reason"},
        )
    await _apply(session, e, fields)
    if "allocations" in body:
        await _set_allocations(session, e, body.get("allocations"))
    after = _snapshot(e)
    changed = {k for k in after if after[k] != before[k]}
    money_changed = bool(changed & (_MONEY_FIELDS | {"total"}))
    paid = await _paid(session, e.id)
    if paid > e.total:
        raise AppError(
            "CC_PAID_MORE", "The total cannot be less than what is already paid.", status_code=409
        )
    back_to_review = correcting and money_changed
    if back_to_review:
        if paid > 0:
            raise AppError(
                "CC_HAS_PAYMENTS",
                "This expense has payments: its amount is not changed. Record a new expense for "
                "the difference, or reverse the payments first.",
                status_code=409,
            )
        e.status, e.approved_by, e.approved_at = "in_review", None, None
        after = _snapshot(e)
        changed = {k for k in after if after[k] != before[k]}
    if not changed and "allocations" not in body:
        return await expense(session, staff, e.id)
    e.updated_at = dt.datetime.now(dt.UTC)
    await session.flush()
    await write_audit(
        session,
        action="cc.expense_corrected" if correcting else "cc.expense_changed",
        entity_type="cc_expense",
        entity_id=str(e.id),
        actor_id=staff.user_id,
        before={k: before[k] for k in changed},
        after={
            **{k: after[k] for k in changed},
            **({"reason": reason} if correcting else {}),
            **({"back_to_review": True} if back_to_review else {}),
        },
        ip=ip,
    )
    return await expense(session, staff, e.id)


async def _set_allocations(session: AsyncSession, e: Expense, parts: Any) -> None:
    """Replace the expense's split. Each part names a platform and / or entity and its amount."""
    if parts is None:
        parts = []
    if not isinstance(parts, list) or len(parts) > 20:
        raise AppError("CC_BAD_SPLIT", "The split is a list of at most 20 parts.", status_code=422)
    await session.execute(
        ExpenseAllocation.__table__.delete().where(ExpenseAllocation.expense_id == e.id)
    )
    seen: set[tuple[Any, Any]] = set()
    for p in parts:
        if not isinstance(p, dict):
            raise AppError(
                "CC_BAD_SPLIT", "Each part names who bears it and its amount.", status_code=422
            )
        plat = await list_id(session, "platform", p.get("platform_id"), "Platform")
        ent = await list_id(session, "entity", p.get("entity_id"), "Legal entity")
        if plat is None and ent is None:
            raise AppError(
                "CC_BAD_SPLIT", "Each part names a platform or a legal entity.", status_code=422
            )
        if (plat, ent) in seen:
            raise AppError(
                "CC_BAD_SPLIT",
                "The same platform and entity appear twice in the split.",
                status_code=422,
            )
        seen.add((plat, ent))
        session.add(
            ExpenseAllocation(
                expense_id=e.id,
                platform_id=plat,
                entity_id=ent,
                amount=money(p.get("amount"), "Part amount"),
            )
        )
    await session.flush()


async def _allocations(session: AsyncSession, expense_id: uuid.UUID) -> list[ExpenseAllocation]:
    return list(
        await session.scalars(
            select(ExpenseAllocation).where(ExpenseAllocation.expense_id == expense_id)
        )
    )


async def _check_split(session: AsyncSession, e: Expense) -> None:
    parts = await _allocations(session, e.id)
    if not parts:
        return
    total = sum((decimal.Decimal(p.amount) for p in parts), ZERO)
    if total != e.total:
        raise AppError(
            "CC_SPLIT_MISMATCH",
            f"The parts add up to {total:,} {e.currency}, "
            f"not the expense's total of {e.total:,} {e.currency}.",
            status_code=422,
            details={"parts": str(total), "total": str(e.total)},
        )
    if not e.allocation_basis:
        raise AppError(
            "CC_MISSING",
            "Say how the shared expense is split (the basis).",
            status_code=422,
            details={"field": "Split basis"},
        )


async def _transition(
    session: AsyncSession,
    staff: Staff,
    e: Expense,
    to: str,
    action: str,
    ip: str | None,
    extra: dict[str, Any] | None = None,
) -> None:
    before = {"status": e.status, "status_reason": e.status_reason}
    e.status = to
    e.updated_at = dt.datetime.now(dt.UTC)
    await session.flush()
    await write_audit(
        session,
        action=action,
        entity_type="cc_expense",
        entity_id=str(e.id),
        actor_id=staff.user_id,
        before=before,
        after={"status": to, "status_reason": e.status_reason, **(extra or {})},
        ip=ip,
    )


async def submit(
    session: AsyncSession, staff: Staff, expense_id: Any, ip: str | None
) -> dict[str, Any]:
    staff.require(AREA, act=True)
    e = await _lock(session, expense_id)
    if e.status != "draft":
        raise AppError("CC_BAD_STATE", "Only a draft is sent for review.", status_code=409)
    missing = [
        w
        for w, v in (
            ("Category", e.category_id),
            ("Platform", e.platform_id),
            ("Legal entity", e.entity_id),
        )
        if v is None
    ]
    if missing:
        raise AppError(
            "CC_MISSING",
            f"{missing[0]} is required before review.",
            status_code=422,
            details={"field": missing[0]},
        )
    await _check_split(session, e)
    e.submitted_by, e.submitted_at = staff.user_id, dt.datetime.now(dt.UTC)
    await _transition(session, staff, e, "in_review", "cc.expense_submitted", ip)
    return await expense(session, staff, e.id)


async def approve(
    session: AsyncSession, staff: Staff, expense_id: Any, ip: str | None
) -> dict[str, Any]:
    e = await _lock(session, expense_id)
    if e.status != "in_review":
        raise AppError("CC_BAD_STATE", "Only an expense in review is approved.", status_code=409)
    if e.total_usd is None:
        raise AppError(
            "CC_NO_RATE",
            f"There is no exchange rate for {e.currency} on the expense's date. "
            "Add one (or give the rate on the expense) before approving.",
            status_code=409,
        )
    staff.require_approve(AREA, e.total_usd)
    if bool(await setting(session, "costs.separate_entry_approval", True)) and staff.user_id in (
        e.created_by,
        e.submitted_by,
    ):
        raise AppError(
            "CC_SEPARATION",
            "Whoever entered or submitted an expense does not approve it. "
            "Another approver is needed.",
            status_code=403,
        )
    await _check_split(session, e)
    e.approved_by, e.approved_at, e.status_reason = staff.user_id, dt.datetime.now(dt.UTC), None
    await _transition(
        session, staff, e, "approved", "cc.expense_approved", ip, {"total_usd": str(e.total_usd)}
    )
    return await expense(session, staff, e.id)


async def reject(
    session: AsyncSession, staff: Staff, expense_id: Any, reason: Any, ip: str | None
) -> dict[str, Any]:
    staff.require_approve(AREA)
    e = await _lock(session, expense_id)
    if e.status != "in_review":
        raise AppError("CC_BAD_STATE", "Only an expense in review is rejected.", status_code=409)
    e.status_reason = required(reason, "Reason", 1000)
    await _transition(session, staff, e, "rejected", "cc.expense_rejected", ip)
    return await expense(session, staff, e.id)


async def cancel(
    session: AsyncSession, staff: Staff, expense_id: Any, reason: Any, ip: str | None
) -> dict[str, Any]:
    staff.require(AREA, act=True)
    e = await _lock(session, expense_id)
    if e.status in ("cancelled", "paid", "partly_paid"):
        raise AppError(
            "CC_BAD_STATE", "A paid or cancelled expense is not cancelled.", status_code=409
        )
    if await _paid(session, e.id) > 0:
        raise AppError(
            "CC_HAS_PAYMENTS", "This expense has payments: reverse them first.", status_code=409
        )
    e.status_reason = required(reason, "Reason", 1000)
    await _transition(session, staff, e, "cancelled", "cc.expense_cancelled", ip)
    # a posted fee or renewal invoice is free to be posted again
    await session.execute(
        ProviderFee.__table__.update().where(ProviderFee.expense_id == e.id).values(expense_id=None)
    )
    await session.execute(
        TechRenewal.__table__.update().where(TechRenewal.expense_id == e.id).values(expense_id=None)
    )
    return await expense(session, staff, e.id)


async def to_draft(
    session: AsyncSession, staff: Staff, expense_id: Any, ip: str | None
) -> dict[str, Any]:
    """A rejected expense (or one in review) goes back to draft to be put right."""
    staff.require(AREA, act=True)
    e = await _lock(session, expense_id)
    if e.status not in ("rejected", "in_review"):
        raise AppError(
            "CC_BAD_STATE",
            "Only a rejected expense, or one in review, goes back to draft.",
            status_code=409,
        )
    e.submitted_by, e.submitted_at = None, None
    await _transition(session, staff, e, "draft", "cc.expense_to_draft", ip)
    return await expense(session, staff, e.id)


# --- payments -------------------------------------------------------------------------------- #
def _settle_state(total: decimal.Decimal, paid: decimal.Decimal) -> str:
    if paid <= 0:
        return "approved"
    return "paid" if paid >= total else "partly_paid"


async def add_payment(
    session: AsyncSession, staff: Staff, expense_id: Any, body: dict[str, Any], ip: str | None
) -> dict[str, Any]:
    staff.require(AREA, act=True)
    e = await _lock(session, expense_id)
    if e.status not in ("approved", "partly_paid"):
        raise AppError(
            "CC_BAD_STATE",
            "Payments are recorded on an approved expense that is not fully paid.",
            status_code=409,
        )
    amount = money(body.get("amount"), "Amount paid")
    assert amount is not None
    if amount <= 0:
        raise AppError("CC_BAD_AMOUNT", "Amount paid is more than zero.", status_code=422)
    paid = await _paid(session, e.id)
    left = e.total - paid
    if amount > left:
        raise AppError(
            "CC_PAID_MORE",
            f"Only {left:,} {e.currency} is left to pay.",
            status_code=422,
            details={"left": str(left)},
        )
    paid_on = day(body.get("paid_on"), "Payment date", allow_none=False)
    assert paid_on is not None
    if paid_on > today():
        raise AppError("CC_BAD_DATE", "A payment is recorded once it is made.", status_code=422)
    p = ExpensePayment(
        expense_id=e.id,
        paid_on=paid_on,
        amount=amount,
        method_id=await list_id(session, "payment_method", body.get("method_id"), "Payment method"),
        account=text(body.get("account"), 200),
        transfer_ref=text(body.get("transfer_ref"), 200),
        note=text(body.get("note"), 1000),
        created_by=staff.user_id,
    )
    session.add(p)
    await session.flush()
    before = e.status
    e.status = _settle_state(e.total, paid + amount)
    e.updated_at = dt.datetime.now(dt.UTC)
    await session.flush()
    await write_audit(
        session,
        action="cc.expense_paid",
        entity_type="cc_expense",
        entity_id=str(e.id),
        actor_id=staff.user_id,
        before={"status": before, "paid": str(paid)},
        after={
            "status": e.status,
            "paid": str(paid + amount),
            "payment": str(p.id),
            "amount": str(amount),
            "paid_on": paid_on.isoformat(),
            "transfer_ref": p.transfer_ref,
        },
        ip=ip,
    )
    return await expense(session, staff, e.id)


async def reverse_payment(
    session: AsyncSession,
    staff: Staff,
    expense_id: Any,
    payment_id: Any,
    reason: Any,
    ip: str | None,
) -> dict[str, Any]:
    """A payment recorded by mistake is taken off, with the reason (kept in the audit log)."""
    staff.require(AREA, act=True)
    e = await _lock(session, expense_id)
    why = required(reason, "Reason", 1000)
    p = await session.get(ExpensePayment, as_uuid(payment_id, "Payment"))
    if p is None or p.expense_id != e.id:
        raise AppError("CC_NOT_FOUND", "Payment not found.", status_code=404)
    before = {
        "status": e.status,
        "payment": str(p.id),
        "amount": str(p.amount),
        "paid_on": iso(p.paid_on),
        "transfer_ref": p.transfer_ref,
    }
    await session.delete(p)
    await session.flush()
    e.status = _settle_state(e.total, await _paid(session, e.id))
    e.updated_at = dt.datetime.now(dt.UTC)
    await session.flush()
    await write_audit(
        session,
        action="cc.expense_payment_reversed",
        entity_type="cc_expense",
        entity_id=str(e.id),
        actor_id=staff.user_id,
        before=before,
        after={"status": e.status, "reason": why},
        ip=ip,
    )
    return await expense(session, staff, e.id)


# --- reading --------------------------------------------------------------------------------- #
def _filters(q: Select, f: dict[str, Any]) -> Select:
    date_col = Expense.due_date if f.get("date_field") == "due_date" else Expense.expense_date
    start, end = day(f.get("start"), "From"), day(f.get("end"), "To")
    if start:
        q = q.where(date_col >= start)
    if end:
        q = q.where(date_col <= end)
    if f.get("status"):
        wanted = [s for s in str(f["status"]).split(",") if s in STATES]
        if str(f["status"]) == "counted":
            wanted = list(COUNTED)
        elif str(f["status"]) == "unpaid":
            wanted = ["approved", "partly_paid"]
        q = q.where(Expense.status.in_(wanted or ["-"]))
    for key, col in (
        ("category", Expense.category_id),
        ("platform", Expense.platform_id),
        ("entity", Expense.entity_id),
        ("department", Expense.department_id),
        ("provider", Expense.provider_id),
        ("property", Expense.property_id),
    ):
        if f.get(key):
            q = q.where(col == as_uuid(f[key], key.title()))
    if f.get("source"):
        q = q.where(Expense.source == str(f["source"]))
    if f.get("overdue"):
        q = q.where(Expense.status.in_(("approved", "partly_paid")), Expense.due_date < today())
    cond = like(
        [
            Expense.ref,
            Expense.description,
            Expense.beneficiary,
            Expense.requested_by,
            Expense.project,
        ],
        f.get("q"),
    )
    if cond is not None:
        q = q.where(cond)
    return q


def _paid_sub():
    return (
        select(
            ExpensePayment.expense_id,
            func.sum(ExpensePayment.amount).label("paid"),
            func.max(ExpensePayment.paid_on).label("last_paid"),
        )
        .group_by(ExpensePayment.expense_id)
        .subquery()
    )


async def rows(
    session: AsyncSession, f: dict[str, Any], *, limit: int | None = 200, offset: int = 0
) -> tuple[int, list[dict[str, Any]], dict[str, Any]]:
    """(count, rows, totals in USD) of the expenses matching the filters."""
    paid = _paid_sub()
    base = _filters(select(Expense.id), f)
    total = int(await session.scalar(select(func.count()).select_from(base.subquery())) or 0)
    q = _filters(
        select(Expense, func.coalesce(paid.c.paid, 0).label("paid"), paid.c.last_paid).outerjoin(
            paid, paid.c.expense_id == Expense.id
        ),
        f,
    ).order_by(Expense.expense_date.desc(), Expense.ref.desc())
    if limit is not None:
        q = q.limit(limit).offset(offset)
    found = (await session.execute(q)).all()
    _n, out, _t = await _shape(session, found)
    # totals over every matching expense, in USD; an expense with no rate is counted apart
    tq = _filters(
        select(
            func.coalesce(
                func.sum(case((Expense.status.in_(COUNTED), Expense.total_usd), else_=0)), 0
            ),
            func.coalesce(
                func.sum(
                    case(
                        (
                            Expense.status.in_(COUNTED),
                            func.coalesce(paid.c.paid, 0) * Expense.fx_rate,
                        ),
                        else_=0,
                    )
                ),
                0,
            ),
            func.count().filter(
                and_(Expense.total_usd.is_(None), Expense.status.notin_(("cancelled", "rejected")))
            ),
            func.count().filter(Expense.status.in_(OPEN)),
        )
        .select_from(Expense)
        .outerjoin(paid, paid.c.expense_id == Expense.id),
        f,
    )
    due, paid_usd, no_rate, open_n = (await session.execute(tq)).one()
    due = decimal.Decimal(due).quantize(CENT)
    paid_usd = decimal.Decimal(paid_usd).quantize(CENT)
    return (
        total,
        out,
        {
            "currency": "USD",
            "due_usd": str(due),
            "paid_usd": str(paid_usd),
            "remaining_usd": str(due - paid_usd),
            "without_rate": int(no_rate),
            "not_yet_approved": int(open_n),
        },
    )


async def listing(
    session: AsyncSession, staff: Staff, f: dict[str, Any], limit: int, offset: int
) -> dict[str, Any]:
    staff.require(AREA)
    count, out, totals = await rows(
        session, f, limit=min(max(limit, 1), 500), offset=max(offset, 0)
    )
    return {"total": count, "rows": out, "totals": totals}


async def history(
    session: AsyncSession, entity_type: str, entity_id: uuid.UUID
) -> list[dict[str, Any]]:
    """The record's audit trail, oldest first: who did what, before and after."""
    found = (
        await session.execute(
            select(AuditLog, User.email)
            .outerjoin(User, User.id == AuditLog.actor_id)
            .where(AuditLog.entity_type == entity_type, AuditLog.entity_id == str(entity_id))
            .order_by(AuditLog.created_at, AuditLog.id)
        )
    ).all()
    return [
        {
            "at": iso(a.created_at),
            "action": a.action,
            "by": email,
            "before": a.before,
            "after": a.after,
        }
        for a, email in found
    ]


async def expense(session: AsyncSession, staff: Staff, expense_id: Any) -> dict[str, Any]:
    """An expense's file: its fields, split, payments, documents, links and history."""
    staff.require(AREA)
    eid = as_uuid(expense_id, "Expense")
    e = await session.get(Expense, eid)
    if e is None:
        raise AppError("CC_NOT_FOUND", "Expense not found.", status_code=404)
    await session.refresh(e)
    _c, listed, _t = await _one(session, e.id)
    row = listed[0]
    parts = await _allocations(session, e.id)
    pay_rows = list(
        await session.scalars(
            select(ExpensePayment)
            .where(ExpensePayment.expense_id == e.id)
            .order_by(ExpensePayment.paid_on, ExpensePayment.created_at)
        )
    )
    lists = await names(
        session,
        {p.platform_id for p in parts}
        | {p.entity_id for p in parts}
        | {p.method_id for p in pay_rows},
    )
    people = await users(
        session, {e.created_by, e.submitted_by, e.approved_by} | {p.created_by for p in pay_rows}
    )
    fees = list(
        await session.scalars(
            select(ProviderFee).where(ProviderFee.expense_id == e.id).order_by(ProviderFee.fee_date)
        )
    )
    renewals = list(
        await session.scalars(select(TechRenewal).where(TechRenewal.expense_id == e.id))
    )
    sep = bool(await setting(session, "costs.separate_entry_approval", True))
    can_approve = (
        e.status == "in_review"
        and staff.can_approve(AREA, e.total_usd)
        and e.total_usd is not None
        and not (sep and staff.user_id in (e.created_by, e.submitted_by))
    )
    row.update(
        {
            "notes": e.notes,
            "allocation_basis": e.allocation_basis,
            "allocations": [
                {
                    "id": str(p.id),
                    "platform": lists.get(p.platform_id),
                    "entity": lists.get(p.entity_id),
                    "amount": str(p.amount),
                }
                for p in parts
            ],
            "payments": [
                {
                    "id": str(p.id),
                    "paid_on": iso(p.paid_on),
                    "amount": str(p.amount),
                    "amount_usd": iso(usd(p.amount, e.fx_rate)),
                    "method": lists.get(p.method_id),
                    "account": staff.show(p.account, BANK),
                    "transfer_ref": p.transfer_ref,
                    "note": p.note,
                    "by": people.get(p.created_by),
                }
                for p in pay_rows
            ],
            "created_by": people.get(e.created_by),
            "created_at": iso(e.created_at),
            "submitted_by": people.get(e.submitted_by),
            "submitted_at": iso(e.submitted_at),
            "approved_by": people.get(e.approved_by),
            "approved_at": iso(e.approved_at),
            "template_id": iso(e.template_id),
            "source_id": iso(e.source_id),
            "fees": [
                {
                    "id": str(x.id),
                    "ref": x.ref,
                    "fee_date": iso(x.fee_date),
                    "total": str(x.total),
                    "currency": x.currency,
                }
                for x in fees
            ],
            "renewals": [
                {
                    "id": str(x.id),
                    "ref": x.ref,
                    "asset_id": str(x.asset_id),
                    "due_date": iso(x.due_date),
                }
                for x in renewals
            ],
            "files": await rec_files.files_of(session, staff, "expense", e.id),
            "history": await history(session, "cc_expense", e.id),
            "may": {
                "edit": staff.can_act(AREA) and e.status not in ("rejected", "cancelled"),
                "submit": staff.can_act(AREA) and e.status == "draft",
                "approve": can_approve,
                "reject": e.status == "in_review" and staff.can_approve(AREA),
                "cancel": staff.can_act(AREA)
                and e.status in ("draft", "in_review", "approved")
                and decimal.Decimal(row["paid"]) == 0,
                "to_draft": staff.can_act(AREA) and e.status in ("rejected", "in_review"),
                "pay": staff.can_act(AREA) and e.status in ("approved", "partly_paid"),
                "upload": staff.can_act(AREA),
            },
            "separation": sep,
        }
    )
    return row


async def _one(
    session: AsyncSession, expense_id: uuid.UUID
) -> tuple[int, list[dict[str, Any]], dict[str, Any]]:
    paid = _paid_sub()
    found = (
        await session.execute(
            select(Expense, func.coalesce(paid.c.paid, 0), paid.c.last_paid)
            .outerjoin(paid, paid.c.expense_id == Expense.id)
            .where(Expense.id == expense_id)
        )
    ).all()
    return await _shape(session, found)


async def _shape(
    session: AsyncSession, found: list[Any]
) -> tuple[int, list[dict[str, Any]], dict[str, Any]]:
    """Rows of (expense, paid, last paid) as the list shows them."""
    exps = [r[0] for r in found]
    lists = await names(
        session,
        {i for e in exps for i in (e.category_id, e.platform_id, e.entity_id, e.department_id)},
    )
    pids = {e.provider_id for e in exps if e.provider_id}
    provs = (
        dict(
            (
                await session.execute(
                    select(Provider.id, Provider.name).where(Provider.id.in_(pids))
                )
            ).all()
        )
        if pids
        else {}
    )
    props = await property_titles(session, {e.property_id for e in exps})
    files = await rec_files.counts(session, "expense", [e.id for e in exps])
    out = []
    for e, paid_amt, last_paid in found:
        paid_amt = decimal.Decimal(paid_amt).quantize(CENT)
        left = e.total - paid_amt if e.status in COUNTED else ZERO
        out.append(
            {
                "id": str(e.id),
                "ref": e.ref,
                "expense_date": iso(e.expense_date),
                "description": e.description,
                "category": lists.get(e.category_id),
                "beneficiary": e.beneficiary,
                "provider": {"id": str(e.provider_id), "name": provs.get(e.provider_id)}
                if e.provider_id
                else None,
                "requested_by": e.requested_by,
                "platform": lists.get(e.platform_id),
                "entity": lists.get(e.entity_id),
                "department": lists.get(e.department_id),
                "property": {"id": str(e.property_id), "title": props.get(e.property_id)}
                if e.property_id
                else None,
                "project": e.project,
                **money_dict(e),
                "due_date": iso(e.due_date),
                "status": e.status,
                "status_reason": e.status_reason,
                "source": e.source,
                "paid": str(paid_amt),
                "remaining": str(left),
                "paid_usd": iso(usd(paid_amt, e.fx_rate)),
                "remaining_usd": iso(usd(left, e.fx_rate)),
                "last_paid_on": iso(last_paid),
                "files": files.get(e.id, 0),
            }
        )
    return len(out), out, {}


# --- summary by dimension (EXP-9) ------------------------------------------------------------ #
DIMENSIONS = ("category", "platform", "entity", "provider", "department", "month")


async def summary(
    session: AsyncSession, staff: Staff, f: dict[str, Any], by: str
) -> dict[str, Any]:
    """Due, paid and remaining in USD per category / platform / entity / provider / department /
    month, over the approved expenses (and after) matching the filters. By platform or entity, a
    split expense counts in each part's share."""
    staff.require(AREA)
    by = choice(by, DIMENSIONS, "Group by", "category")
    _n, found, totals = await rows(session, {**f, "status": "counted"}, limit=None)
    groups: dict[str, dict[str, Any]] = {}
    split: dict[uuid.UUID, list[ExpenseAllocation]] = {}
    if by in ("platform", "entity") and found:
        for p in await session.scalars(
            select(ExpenseAllocation).where(
                ExpenseAllocation.expense_id.in_([uuid.UUID(r["id"]) for r in found])
            )
        ):
            split.setdefault(p.expense_id, []).append(p)
    part_names = (
        await names(session, {getattr(p, f"{by}_id") for ps in split.values() for p in ps})
        if split
        else {}
    )

    def add(
        key: str, label: Any, due: decimal.Decimal | None, paid: decimal.Decimal | None
    ) -> None:
        g = groups.setdefault(
            key,
            {
                "key": key,
                "label": label,
                "due_usd": ZERO,
                "paid_usd": ZERO,
                "count": 0,
                "without_rate": 0,
            },
        )
        g["count"] += 1
        if due is None:
            g["without_rate"] += 1
            return
        g["due_usd"] += due
        g["paid_usd"] += paid or ZERO

    for r in found:
        due = decimal.Decimal(r["total_usd"]) if r["total_usd"] is not None else None
        paid = decimal.Decimal(r["paid_usd"]) if r["paid_usd"] is not None else None
        parts = split.get(uuid.UUID(r["id"]))
        if parts:
            total = decimal.Decimal(r["total"]) or decimal.Decimal(1)
            for p in parts:
                share = decimal.Decimal(p.amount) / total
                pid = getattr(p, f"{by}_id")
                label = part_names.get(pid) if pid else None
                add(
                    str(pid) if pid else "none",
                    label,
                    None if due is None else (due * share).quantize(CENT),
                    None if paid is None else (paid * share).quantize(CENT),
                )
            continue
        if by == "month":
            key = r["expense_date"][:7]
            label: Any = key
        else:
            ref = r.get(by)
            key = ref["id"] if ref else "none"
            label = ref
        add(key, label, due, paid)
    out = sorted(groups.values(), key=lambda g: g["due_usd"], reverse=True)
    for g in out:
        g["remaining_usd"] = str(g["due_usd"] - g["paid_usd"])
        g["due_usd"], g["paid_usd"] = str(g["due_usd"]), str(g["paid_usd"])
    return {"by": by, "groups": out, "totals": totals}


# --- recurring ------------------------------------------------------------------------------- #
def _template_dict(t: ExpenseTemplate, lists: dict) -> dict[str, Any]:
    return {
        "id": str(t.id),
        "ref": t.ref,
        "description": t.description,
        "category": lists.get(t.category_id),
        "beneficiary": t.beneficiary,
        "provider_id": iso(t.provider_id),
        "platform": lists.get(t.platform_id),
        "entity": lists.get(t.entity_id),
        "department": lists.get(t.department_id),
        "currency": t.currency,
        "amount": str(t.amount),
        "tax": str(t.tax),
        "every": t.every,
        "next_date": iso(t.next_date),
        "end_date": iso(t.end_date),
        "due_days": t.due_days,
        "active": t.active,
    }


async def templates(session: AsyncSession, staff: Staff) -> list[dict[str, Any]]:
    staff.require(AREA)
    rows_ = list(
        await session.scalars(
            select(ExpenseTemplate).order_by(
                ExpenseTemplate.active.desc(), ExpenseTemplate.next_date
            )
        )
    )
    lists = await names(
        session,
        {i for t in rows_ for i in (t.category_id, t.platform_id, t.entity_id, t.department_id)},
    )
    return [_template_dict(t, lists) for t in rows_]


async def save_template(
    session: AsyncSession, staff: Staff, template_id: Any, body: dict[str, Any], ip: str | None
) -> dict[str, Any]:
    staff.require(AREA, act=True)
    if template_id:
        t = await session.get(
            ExpenseTemplate, as_uuid(template_id, "Recurring expense"), with_for_update=True
        )
        if t is None:
            raise AppError("CC_NOT_FOUND", "Recurring expense not found.", status_code=404)
    else:
        t = ExpenseTemplate(created_by=staff.user_id, currency="USD", tax=ZERO)
    before = None if not template_id else _template_dict(t, {})
    if "description" in body or not template_id:
        t.description = required(body.get("description"), "Description", 1000)
    for f, kind, what in (
        ("category_id", "expense_category", "Category"),
        ("platform_id", "platform", "Platform"),
        ("entity_id", "entity", "Legal entity"),
        ("department_id", "department", "Department"),
    ):
        if f in body:
            setattr(t, f, await list_id(session, kind, body.get(f), what, keep=getattr(t, f)))
    if "beneficiary" in body:
        t.beneficiary = text(body.get("beneficiary"), 300)
    if "provider_id" in body:
        t.provider_id = await _provider(session, body.get("provider_id"))
    if "currency" in body:
        t.currency = currency(body.get("currency"))
    if "amount" in body or not template_id:
        t.amount = money(body.get("amount"), "Amount")  # type: ignore[assignment]
    if "tax" in body:
        t.tax = money(body.get("tax") or "0", "Tax")  # type: ignore[assignment]
    if "every" in body or not template_id:
        t.every = choice(body.get("every"), EVERY, "Repeats", "month")
    if "next_date" in body or not template_id:
        t.next_date = day(body.get("next_date"), "Next date", allow_none=False)  # type: ignore[assignment]
    if "end_date" in body:
        t.end_date = day(body.get("end_date"), "Ends on")
    if "due_days" in body:
        try:
            t.due_days = max(0, min(365, int(body.get("due_days") or 0)))
        except (TypeError, ValueError):
            raise AppError(
                "CC_BAD_AMOUNT", "Days to pay is a whole number.", status_code=422
            ) from None
    if "active" in body:
        t.active = bool(body["active"])
    if t.end_date and t.end_date < t.next_date:
        raise AppError("CC_BAD_DATE", "The end date is after the next date.", status_code=422)
    session.add(t)
    await session.flush()
    await write_audit(
        session,
        action="cc.expense_template_saved",
        entity_type="cc_expense_template",
        entity_id=str(t.id),
        actor_id=staff.user_id,
        before=before,
        after=_template_dict(t, {}),
        ip=ip,
    )
    lists = await names(session, {t.category_id, t.platform_id, t.entity_id, t.department_id})
    return _template_dict(t, lists)


def _next(d: dt.date, every: str) -> dt.date:
    months = {"month": 1, "quarter": 3, "year": 12}[every]
    m = d.month - 1 + months
    y, m = d.year + m // 12, m % 12 + 1
    return dt.date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


async def run_recurring(session: AsyncSession, on: dt.date) -> int:
    """Make the drafts of every active recurring expense due on or before ``on`` (each due date
    once; a template behind by several periods catches up). Returns how many were made."""
    made = 0
    for t in list(
        await session.scalars(
            select(ExpenseTemplate)
            .where(ExpenseTemplate.active, ExpenseTemplate.next_date <= on)
            .with_for_update(skip_locked=True)
        )
    ):
        guard = 0
        while (
            t.next_date <= on and (t.end_date is None or t.next_date <= t.end_date) and guard < 60
        ):
            guard += 1
            e = await create(
                session,
                None,  # type: ignore[arg-type]
                {
                    "expense_date": t.next_date.isoformat(),
                    "description": t.description,
                    "category_id": t.category_id,
                    "beneficiary": t.beneficiary,
                    "provider_id": t.provider_id,
                    "platform_id": t.platform_id,
                    "entity_id": t.entity_id,
                    "department_id": t.department_id,
                    "currency": t.currency,
                    "amount": str(t.amount),
                    "tax": str(t.tax),
                    "due_date": (t.next_date + dt.timedelta(days=t.due_days)).isoformat(),
                    "notes": f"Made from the recurring expense {t.ref}.",
                },
                None,
                source="recurring",
                template_id=t.id,
                actor=t.created_by,
            )
            _ = e
            made += 1
            t.next_date = _next(t.next_date, t.every)
        if t.end_date is not None and t.next_date > t.end_date:
            t.active = False
    await session.flush()
    return made


# --- downloads (EXP-9) ----------------------------------------------------------------------- #
HEADER = [
    "Reference",
    "Date",
    "Description",
    "Category",
    "Paid to",
    "Provider",
    "Requested by",
    "Platform",
    "Legal entity",
    "Department",
    "Property",
    "Project",
    "Currency",
    "Amount",
    "Tax",
    "Total",
    "Rate to USD",
    "Rate date",
    "Total (USD)",
    "Paid",
    "Remaining",
    "Paid (USD)",
    "Remaining (USD)",
    "Due date",
    "Last paid on",
    "Status",
    "Reason",
    "Source",
    "Documents",
]


def csv_rows(found: list[dict[str, Any]]) -> list[list[Any]]:
    def nm(x: Any) -> Any:
        return x.get("name") if isinstance(x, dict) else x

    return [
        [
            r["ref"],
            r["expense_date"],
            r["description"],
            nm(r["category"]),
            r["beneficiary"],
            r["provider"]["name"] if r["provider"] else None,
            r["requested_by"],
            nm(r["platform"]),
            nm(r["entity"]),
            nm(r["department"]),
            r["property"]["title"] if r["property"] else None,
            r["project"],
            r["currency"],
            r["amount"],
            r["tax"],
            r["total"],
            r["fx_rate"],
            r["fx_date"],
            r["total_usd"],
            r["paid"],
            r["remaining"],
            r["paid_usd"],
            r["remaining_usd"],
            r["due_date"],
            r["last_paid_on"],
            r["status"],
            r["status_reason"],
            r["source"],
            r["files"],
        ]
        for r in found
    ]


PAYMENT_HEADER = [
    "Expense",
    "Description",
    "Paid on",
    "Currency",
    "Amount",
    "Amount (USD)",
    "Method",
    "Account",
    "Transfer reference",
    "Due date",
    "Platform",
    "Legal entity",
    "Category",
]


async def payment_rows(session: AsyncSession, staff: Staff, f: dict[str, Any]) -> list[list[Any]]:
    """Every payment made in the period (cash basis), with its expense's due date beside it."""
    start, end = day(f.get("start"), "From"), day(f.get("end"), "To")
    q = select(ExpensePayment, Expense).join(Expense, Expense.id == ExpensePayment.expense_id)
    if start:
        q = q.where(ExpensePayment.paid_on >= start)
    if end:
        q = q.where(ExpensePayment.paid_on <= end)
    for key, col in (
        ("platform", Expense.platform_id),
        ("entity", Expense.entity_id),
        ("category", Expense.category_id),
        ("provider", Expense.provider_id),
    ):
        if f.get(key):
            q = q.where(col == as_uuid(f[key], key.title()))
    found = (await session.execute(q.order_by(ExpensePayment.paid_on, Expense.ref))).all()
    lists = await names(
        session,
        {i for p, e in found for i in (p.method_id, e.platform_id, e.entity_id, e.category_id)},
    )

    def nm(i: Any) -> Any:
        return lists[i]["name"] if i in lists else None

    return [
        [
            e.ref,
            e.description,
            iso(p.paid_on),
            e.currency,
            str(p.amount),
            iso(usd(p.amount, e.fx_rate)),
            nm(p.method_id),
            staff.show(p.account, BANK),
            p.transfer_ref,
            iso(e.due_date),
            nm(e.platform_id),
            nm(e.entity_id),
            nm(e.category_id),
        ]
        for p, e in found
    ]


def filters_text(f: dict[str, Any]) -> str:
    parts = [
        f"{k}={v}"
        for k, v in sorted(f.items())
        if v not in (None, "", False) and k not in ("limit", "offset")
    ]
    return "; ".join(parts) or "none"


async def export_list(
    session: AsyncSession, staff: Staff, f: dict[str, Any], ip: str | None
) -> tuple[bytes, str]:
    """The expenses matching the filters (all of them, or the records / columns chosen when the
    download is prepared in the background)."""
    from app.services.control.export import check_size, csv_download

    staff.require(AREA)
    staff.require_export(AREA)
    count = int(
        await session.scalar(
            select(func.count()).select_from(_filters(select(Expense.id), f).subquery())
        )
        or 0
    )
    check_size(count)
    _n, found, _t = await rows(session, f, limit=None)
    return await csv_download(
        session,
        staff,
        list_key="records_expenses",
        title="Expenses: due, paid and remaining",
        entity_type="cc_expense",
        filters_text=filters_text(f),
        header=HEADER,
        rows=csv_rows(found),
        ip=ip,
    )


async def export_payments(
    session: AsyncSession, staff: Staff, f: dict[str, Any], ip: str | None
) -> tuple[bytes, str]:
    from app.services.control.export import check_size, csv_download

    staff.require(AREA)
    staff.require_export(AREA)
    found = await payment_rows(session, staff, f)
    check_size(len(found))
    return await csv_download(
        session,
        staff,
        list_key="records_expense_payments",
        title="Expense payments (cash basis)",
        entity_type="cc_expense",
        filters_text=filters_text(f),
        header=PAYMENT_HEADER,
        rows=found,
        ip=ip,
    )


SUMMARY_HEADER = [
    "Group",
    "Expenses",
    "Due (USD)",
    "Paid (USD)",
    "Remaining (USD)",
    "Without a rate",
]


async def export_summary(
    session: AsyncSession, staff: Staff, f: dict[str, Any], ip: str | None
) -> tuple[bytes, str]:
    from app.services.control.export import csv_download

    staff.require_export(AREA)
    data = await summary(session, staff, f, f.get("by") or "category")

    def label(g: dict[str, Any]) -> Any:
        lab = g["label"]
        return lab.get("name") if isinstance(lab, dict) else (lab or "Not set")

    return await csv_download(
        session,
        staff,
        list_key="records_expense_summary",
        title=f"Expenses by {data['by']}",
        entity_type="cc_expense",
        filters_text=filters_text(f),
        header=SUMMARY_HEADER,
        rows=[
            [
                label(g),
                g["count"],
                g["due_usd"],
                g["paid_usd"],
                g["remaining_usd"],
                g["without_rate"],
            ]
            for g in data["groups"]
        ],
        ip=ip,
    )
