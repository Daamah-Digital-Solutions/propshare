"""Technical assets, subscriptions and renewals (client letter 2026-12-15, R3: AST-1 … AST-8 and
the protection of access data).

* An asset (AST-) is anything the platform runs on: a domain, a server, hosting, a database,
  storage, backups, email, software, development and maintenance work, an AI service, a
  security certificate, a licence. It names its provider, the platforms that use it, how critical
  it is, who owns the account, who administers it, the contract, the dates, the cost and cycle.
* Its status shows "active", "due for renewal" (inside its alert window), "overdue", "suspended"
  or "cancelled"; every change is in the audit trail with who made it.
* A renewal (RNW-) is one due date with an assignee. Alerts go out (in the app and by email) at the
  asset's days, or the default 30 / 15 / 7, then once when overdue. Marking it done records the
  new end date and opens the next renewal; it may make the expense in the expense register.
  Cancelling before the date records why, and may end the service.
* Secrets are NEVER stored here: only where they are kept (the vault), the reference inside it and
  who may open it. The reference is shown to those who act on technology, each look audited.
"""

from __future__ import annotations

import datetime as dt
import decimal
import uuid
from typing import Any

from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import write_audit
from app.core.errors import AppError
from app.models import CcList, Expense, Provider, RightsRecord, TechAsset, TechRenewal
from app.services.control import rec_expenses, rec_files
from app.services.control.access import Staff
from app.services.control.rec_common import (
    CENT,
    alert_days,
    as_uuid,
    choice,
    clean_days,
    currency,
    day,
    iso,
    like,
    list_id,
    money,
    names,
    rate_for,
    required,
    staff_user,
    text,
    today,
    users,
)

AREA = "tech"
CRITICALITY = ("critical", "high", "medium", "low")
CYCLES = ("monthly", "quarterly", "yearly", "one_time", "usage", "free")
STATUSES = ("active", "suspended", "cancelled")
PER_YEAR = {"monthly": 12, "quarterly": 4, "yearly": 1}
ZERO = decimal.Decimal("0.00")

_TEXT = {
    "name": 300,
    "description": 4000,
    "administrators": 1000,
    "provider_contact": 1000,
    "subscription_no": 200,
    "secret_vault": 300,
    "secret_holders": 1000,
    "backup_owner": 300,
    "backup_location": 500,
    "backup_frequency": 200,
    "last_restore_result": 1000,
    "notes": 4000,
}
_DATES = {
    "start_date": "Start date",
    "end_date": "End date",
    "renewal_date": "Renewal date",
    "last_restore_test": "Last restore test",
}


def _snapshot(a: TechAsset) -> dict[str, Any]:
    keys = (
        "name",
        "description",
        "category_id",
        "provider_id",
        "platform_ids",
        "criticality",
        "entity_id",
        "owner_id",
        "administrators",
        "provider_contact",
        "admin_url",
        "subscription_no",
        "start_date",
        "end_date",
        "renewal_date",
        "billing_cycle",
        "currency",
        "cost",
        "auto_renew",
        "status",
        "secret_vault",
        "secret_holders",
        "backup_owner",
        "backup_location",
        "backup_frequency",
        "last_restore_test",
        "last_restore_result",
        "alert_days",
        "notes",
    )
    out = {k: iso(getattr(a, k)) for k in keys}
    out["secret_ref"] = "(set)" if a.secret_ref else None  # never the reference in the trail
    return out


async def _apply(session: AsyncSession, a: TechAsset, body: dict[str, Any]) -> None:
    for k, n in _TEXT.items():
        if k in body:
            setattr(a, k, text(body.get(k), n))
    if "name" in body:
        a.name = required(body.get("name"), "Name", 300)
    if "admin_url" in body:
        url = text(body.get("admin_url"), 500)
        if url and not url.lower().startswith("https://"):
            raise AppError(
                "CC_BAD_LINK", "The management link starts with https://.", status_code=422
            )
        a.admin_url = url
    if "secret_ref" in body:
        a.secret_ref = text(body.get("secret_ref"), 300)
    if "category_id" in body:
        a.category_id = await list_id(
            session, "asset_category", body.get("category_id"), "Category", keep=a.category_id
        )
    if "entity_id" in body:
        a.entity_id = await list_id(
            session, "entity", body.get("entity_id"), "Legal entity", keep=a.entity_id
        )
    if "platform_ids" in body:
        ids = body.get("platform_ids") or []
        if not isinstance(ids, list) or len(ids) > 20:
            raise AppError("CC_BAD_CHOICE", "Platforms: pick from the list.", status_code=422)
        keep = {str(x) for x in (a.platform_ids or [])}
        out = []
        for x in ids:
            pid = await list_id(
                session,
                "platform",
                x,
                "Platform",
                keep=as_uuid(x, "Platform") if str(x) in keep else None,
            )
            if pid and str(pid) not in out:
                out.append(str(pid))
        a.platform_ids = out
    if "provider_id" in body:
        pid = as_uuid(body.get("provider_id"), "Provider")
        if pid is not None and await session.get(Provider, pid) is None:
            raise AppError("CC_NOT_FOUND", "Provider not found.", status_code=404)
        a.provider_id = pid
    if "owner_id" in body:
        a.owner_id = await staff_user(session, body.get("owner_id"), "Responsible")
    if "criticality" in body:
        a.criticality = choice(body.get("criticality"), CRITICALITY, "Importance", "medium")
    if "billing_cycle" in body:
        a.billing_cycle = choice(body.get("billing_cycle"), CYCLES, "Billing cycle", "yearly")
    if "currency" in body:
        a.currency = currency(body.get("currency"))
    if "cost" in body:
        a.cost = money(body.get("cost") or "0", "Cost")  # type: ignore[assignment]
    if "auto_renew" in body:
        a.auto_renew = bool(body.get("auto_renew"))
    for k, what in _DATES.items():
        if k in body:
            setattr(a, k, day(body.get(k), what))
    if "alert_days" in body:
        a.alert_days = (
            None if body.get("alert_days") in (None, "", []) else clean_days(body.get("alert_days"))
        )
    if a.start_date and a.end_date and a.end_date < a.start_date:
        raise AppError("CC_BAD_DATE", "The end date is before the start date.", status_code=422)


def _due_on(a: TechAsset) -> dt.date | None:
    return a.renewal_date or a.end_date


async def _open_renewal(session: AsyncSession, asset_id: uuid.UUID) -> TechRenewal | None:
    return (
        await session.scalars(
            select(TechRenewal)
            .where(TechRenewal.asset_id == asset_id, TechRenewal.status == "upcoming")
            .order_by(TechRenewal.due_date)
        )
    ).first()


async def _ensure_renewal(
    session: AsyncSession, a: TechAsset, actor: uuid.UUID | None
) -> TechRenewal | None:
    """An active asset with a renewal (or end) date always has its upcoming renewal; its date and
    amount follow the asset while nobody has worked on it."""
    due = _due_on(a)
    open_ = await _open_renewal(session, a.id)
    if a.status != "active" or due is None or a.billing_cycle == "free":
        return open_
    if open_ is None:
        open_ = TechRenewal(
            asset_id=a.id,
            due_date=due,
            currency=a.currency,
            amount=a.cost,
            assignee_id=a.owner_id,
            status="upcoming",
            created_by=actor,
            alerts_sent=[],
        )
        session.add(open_)
        await session.flush()
    elif not open_.alerts_sent:
        open_.due_date, open_.currency, open_.amount = due, a.currency, a.cost
        open_.assignee_id = open_.assignee_id or a.owner_id
    return open_


async def create(
    session: AsyncSession, staff: Staff, body: dict[str, Any], ip: str | None
) -> dict[str, Any]:
    staff.require(AREA, act=True)
    a = TechAsset(
        status="active",
        currency="USD",
        cost=ZERO,
        criticality="medium",
        billing_cycle="yearly",
        platform_ids=[],
        created_by=staff.user_id,
    )
    body = {"name": body.get("name"), **body}
    await _apply(session, a, body)
    session.add(a)
    await session.flush()
    await _ensure_renewal(session, a, staff.user_id)
    await write_audit(
        session,
        action="cc.asset_created",
        entity_type="cc_asset",
        entity_id=str(a.id),
        actor_id=staff.user_id,
        after={**_snapshot(a), "ref": a.ref},
        ip=ip,
    )
    return await asset(session, staff, a.id)


async def _lock(session: AsyncSession, asset_id: Any) -> TechAsset:
    aid = as_uuid(asset_id, "Asset")
    a = (
        await session.execute(select(TechAsset).where(TechAsset.id == aid).with_for_update())
    ).scalar_one_or_none()
    if a is None:
        raise AppError("CC_NOT_FOUND", "Asset not found.", status_code=404)
    return a


async def update(
    session: AsyncSession, staff: Staff, asset_id: Any, body: dict[str, Any], ip: str | None
) -> dict[str, Any]:
    staff.require(AREA, act=True)
    a = await _lock(session, asset_id)
    body = dict(body)
    new_status = body.pop("status", None)
    reason = text(body.pop("reason", None), 1000)
    before = _snapshot(a)
    await _apply(session, a, body)
    if new_status is not None and new_status != a.status:
        a.status = choice(new_status, STATUSES, "Status")
        if a.status != "active" and not reason:
            raise AppError(
                "CC_MISSING", "Say why the service is suspended or cancelled.", status_code=422
            )
        if a.status == "cancelled":
            a.auto_renew = False
            open_ = await _open_renewal(session, a.id)
            if open_ is not None:
                open_.status, open_.cancel_reason = "cancelled", reason or "Service cancelled"
    after = _snapshot(a)
    changed = {k for k in after if after[k] != before[k]}
    if changed:
        a.updated_at = dt.datetime.now(dt.UTC)
        await session.flush()
        await _ensure_renewal(session, a, staff.user_id)
        await write_audit(
            session,
            action="cc.asset_status_changed" if "status" in changed else "cc.asset_changed",
            entity_type="cc_asset",
            entity_id=str(a.id),
            actor_id=staff.user_id,
            before={k: before[k] for k in changed},
            after={**{k: after[k] for k in changed}, **({"reason": reason} if reason else {})},
            ip=ip,
        )
    return await asset(session, staff, a.id)


async def reveal_secret(
    session: AsyncSession, staff: Staff, asset_id: Any, ip: str | None
) -> dict[str, Any]:
    """Where the asset's access data is kept: shown to those who act on technology, each look
    audited (the data itself is never here)."""
    staff.require(AREA, act=True)
    a = await session.get(TechAsset, as_uuid(asset_id, "Asset"))
    if a is None:
        raise AppError("CC_NOT_FOUND", "Asset not found.", status_code=404)
    await write_audit(
        session,
        action="cc.secret_ref_viewed",
        entity_type="cc_asset",
        entity_id=str(a.id),
        actor_id=staff.user_id,
        after={"ref": a.ref},
        ip=ip,
    )
    return {
        "secret_vault": a.secret_vault,
        "secret_ref": a.secret_ref,
        "secret_holders": a.secret_holders,
    }


# --- renewals -------------------------------------------------------------------------------- #
async def _lock_renewal(session: AsyncSession, renewal_id: Any) -> TechRenewal:
    rid = as_uuid(renewal_id, "Renewal")
    r = (
        await session.execute(select(TechRenewal).where(TechRenewal.id == rid).with_for_update())
    ).scalar_one_or_none()
    if r is None:
        raise AppError("CC_NOT_FOUND", "Renewal not found.", status_code=404)
    return r


async def update_renewal(
    session: AsyncSession, staff: Staff, renewal_id: Any, body: dict[str, Any], ip: str | None
) -> dict[str, Any]:
    staff.require(AREA, act=True)
    r = await _lock_renewal(session, renewal_id)
    if r.status != "upcoming":
        raise AppError("CC_RENEWAL_CLOSED", "This renewal is closed.", status_code=409)
    before = {
        "due_date": iso(r.due_date),
        "amount": iso(r.amount),
        "currency": r.currency,
        "assignee_id": iso(r.assignee_id),
        "note": r.note,
    }
    if "due_date" in body:
        r.due_date = day(body.get("due_date"), "Due date", allow_none=False)  # type: ignore[assignment]
        r.alerts_sent = []
    if "amount" in body:
        r.amount = money(body.get("amount") or "0", "Amount")  # type: ignore[assignment]
    if "currency" in body:
        r.currency = currency(body.get("currency"))
    if "assignee_id" in body:
        r.assignee_id = await staff_user(session, body.get("assignee_id"), "Assignee")
    if "note" in body:
        r.note = text(body.get("note"), 2000)
    after = {
        "due_date": iso(r.due_date),
        "amount": iso(r.amount),
        "currency": r.currency,
        "assignee_id": iso(r.assignee_id),
        "note": r.note,
    }
    changed = {k for k in after if after[k] != before[k]}
    if changed:
        await session.flush()
        await write_audit(
            session,
            action="cc.renewal_changed",
            entity_type="cc_asset",
            entity_id=str(r.asset_id),
            actor_id=staff.user_id,
            before={"renewal": r.ref, **{k: before[k] for k in changed}},
            after={k: after[k] for k in changed},
            ip=ip,
        )
    return await asset(session, staff, r.asset_id)


async def renewal_done(
    session: AsyncSession, staff: Staff, renewal_id: Any, body: dict[str, Any], ip: str | None
) -> dict[str, Any]:
    """Record the renewal as done: the asset's new end date (and next renewal date), the amount
    paid, optionally the expense it makes in the register (or one already there)."""
    staff.require(AREA, act=True)
    r = await _lock_renewal(session, renewal_id)
    if r.status != "upcoming":
        raise AppError("CC_RENEWAL_CLOSED", "This renewal is closed.", status_code=409)
    a = await _lock(session, r.asset_id)
    new_end = day(body.get("new_end_date"), "New end date", allow_none=False)
    assert new_end is not None
    if new_end <= (a.end_date or dt.date.min) and new_end <= r.due_date:
        raise AppError("CC_BAD_DATE", "The new end date is after the current one.", status_code=422)
    if "amount" in body:
        r.amount = money(body.get("amount") or "0", "Amount")  # type: ignore[assignment]
    if "currency" in body:
        r.currency = currency(body.get("currency"))
    if body.get("expense_id"):
        eid = as_uuid(body.get("expense_id"), "Expense")
        staff.require("costs")
        if eid is None or await session.get(Expense, eid) is None:
            raise AppError("CC_NOT_FOUND", "Expense not found.", status_code=404)
        r.expense_id = eid
    elif body.get("record_expense"):
        staff.require("costs", act=True)
        cat = await session.scalar(
            select(CcList.id).where(CcList.kind == "expense_category", CcList.key == "technology")
        )
        prov = await session.get(Provider, a.provider_id) if a.provider_id else None
        e = await rec_expenses.create(
            session,
            staff,
            {
                "expense_date": today().isoformat(),
                "description": f"Renewal of {a.name} ({r.ref}) to {new_end.isoformat()}",
                "category_id": str(cat) if cat else None,
                "provider_id": str(a.provider_id) if a.provider_id else None,
                "beneficiary": prov.name if prov else None,
                "platform_id": a.platform_ids[0] if len(a.platform_ids or []) == 1 else None,
                "entity_id": str(a.entity_id) if a.entity_id else None,
                "currency": r.currency,
                "amount": str(r.amount),
                "due_date": r.due_date.isoformat(),
            },
            ip,
            source="renewal",
            source_id=r.id,
        )
        r.expense_id = e.id
    r.status, r.done_at, r.done_by, r.new_end_date = (
        "done",
        dt.datetime.now(dt.UTC),
        staff.user_id,
        new_end,
    )
    r.note = text(body.get("note"), 2000) or r.note
    before = _snapshot(a)
    a.end_date = new_end
    next_renewal = day(body.get("next_renewal_date"), "Next renewal date")
    a.renewal_date = next_renewal or new_end
    if a.status == "suspended" and body.get("reactivate"):
        a.status = "active"
    a.updated_at = dt.datetime.now(dt.UTC)
    await session.flush()
    nxt = await _ensure_renewal(session, a, staff.user_id)
    after = _snapshot(a)
    await write_audit(
        session,
        action="cc.renewal_done",
        entity_type="cc_asset",
        entity_id=str(a.id),
        actor_id=staff.user_id,
        before={k: before[k] for k in after if after[k] != before[k]},
        after={
            "renewal": r.ref,
            "new_end_date": new_end.isoformat(),
            "amount": str(r.amount),
            "currency": r.currency,
            "expense_id": iso(r.expense_id),
            "next": nxt.ref if nxt else None,
        },
        ip=ip,
    )
    return await asset(session, staff, a.id)


async def renewal_cancel(
    session: AsyncSession, staff: Staff, renewal_id: Any, body: dict[str, Any], ip: str | None
) -> dict[str, Any]:
    """Cancel before the renewal (AST-7): why, and whether the service ends with it (the asset is
    then cancelled at its end date, auto renewal off)."""
    staff.require(AREA, act=True)
    r = await _lock_renewal(session, renewal_id)
    if r.status != "upcoming":
        raise AppError("CC_RENEWAL_CLOSED", "This renewal is closed.", status_code=409)
    reason = text(body.get("reason"), 1000)
    if not reason:
        raise AppError("CC_MISSING", "Say why the renewal is cancelled.", status_code=422)
    a = await _lock(session, r.asset_id)
    r.status, r.cancel_reason, r.done_at, r.done_by = (
        "cancelled",
        reason,
        dt.datetime.now(dt.UTC),
        staff.user_id,
    )
    before = _snapshot(a)
    if body.get("end_service", True):
        a.auto_renew = False
        a.status = "cancelled"
        a.renewal_date = None
    a.updated_at = dt.datetime.now(dt.UTC)
    await session.flush()
    after = _snapshot(a)
    await write_audit(
        session,
        action="cc.renewal_cancelled",
        entity_type="cc_asset",
        entity_id=str(a.id),
        actor_id=staff.user_id,
        before={k: before[k] for k in after if after[k] != before[k]},
        after={
            "renewal": r.ref,
            "reason": reason,
            "service_ended": bool(body.get("end_service", True)),
        },
        ip=ip,
    )
    if not body.get("end_service", True):
        await _ensure_renewal(session, a, staff.user_id)
    return await asset(session, staff, a.id)


# --- reading --------------------------------------------------------------------------------- #
def shown_status(a: TechAsset, due: dt.date | None, days: list[int], on: dt.date) -> str:
    """What the list shows: the stored status, or "due" inside the alert window, or "overdue"."""
    if a.status != "active" or due is None:
        return a.status
    if due < on:
        return "overdue"
    if (due - on).days <= max(days or [30]):
        return "due"
    return "active"


def _filters(q: Select, f: dict[str, Any]) -> Select:
    for key, col in (
        ("category", TechAsset.category_id),
        ("provider", TechAsset.provider_id),
        ("entity", TechAsset.entity_id),
        ("owner", TechAsset.owner_id),
    ):
        if f.get(key):
            q = q.where(col == as_uuid(f[key], key.title()))
    if f.get("platform"):
        q = q.where(TechAsset.platform_ids.contains([str(as_uuid(f["platform"], "Platform"))]))
    if f.get("criticality") in CRITICALITY:
        q = q.where(TechAsset.criticality == f["criticality"])
    if f.get("cycle") in CYCLES:
        q = q.where(TechAsset.billing_cycle == f["cycle"])
    if f.get("status") in STATUSES:
        q = q.where(TechAsset.status == f["status"])
    cond = like(
        [
            TechAsset.ref,
            TechAsset.name,
            TechAsset.description,
            TechAsset.subscription_no,
            TechAsset.notes,
        ],
        f.get("q"),
    )
    if cond is not None:
        q = q.where(cond)
    return q


async def _shape(
    session: AsyncSession, staff: Staff, rows_: list[TechAsset]
) -> list[dict[str, Any]]:
    on = today()
    default_days = await alert_days(session)
    ids = [a.id for a in rows_]
    lists = await names(
        session,
        {i for a in rows_ for i in (a.category_id, a.entity_id)}
        | {as_uuid(p) for a in rows_ for p in (a.platform_ids or [])},
    )
    provs = dict(
        (
            await session.execute(
                select(Provider.id, Provider.name).where(
                    Provider.id.in_(
                        {a.provider_id for a in rows_ if a.provider_id} or {uuid.uuid4()}
                    )
                )
            )
        ).all()
    )
    opens: dict[uuid.UUID, TechRenewal] = {}
    for r in await session.scalars(
        select(TechRenewal)
        .where(TechRenewal.asset_id.in_(ids or [uuid.uuid4()]), TechRenewal.status == "upcoming")
        .order_by(TechRenewal.due_date.desc())
    ):
        opens[r.asset_id] = r
    people = await users(
        session, {a.owner_id for a in rows_} | {r.assignee_id for r in opens.values()}
    )
    files = await rec_files.counts(session, "asset", ids)
    act = staff.can_act(AREA)
    out = []
    for a in rows_:
        r = opens.get(a.id)
        due = r.due_date if r else _due_on(a)
        days = a.alert_days or default_days
        out.append(
            {
                "id": str(a.id),
                "ref": a.ref,
                "name": a.name,
                "description": a.description,
                "category": lists.get(a.category_id),
                "provider": {"id": str(a.provider_id), "name": provs.get(a.provider_id)}
                if a.provider_id
                else None,
                "platforms": [
                    lists[as_uuid(p)] for p in (a.platform_ids or []) if as_uuid(p) in lists
                ],
                "criticality": a.criticality,
                "entity": lists.get(a.entity_id),
                "owner": people.get(a.owner_id),
                "administrators": a.administrators,
                "provider_contact": a.provider_contact,
                "admin_url": a.admin_url,
                "subscription_no": a.subscription_no,
                "start_date": iso(a.start_date),
                "end_date": iso(a.end_date),
                "renewal_date": iso(a.renewal_date),
                "billing_cycle": a.billing_cycle,
                "currency": a.currency,
                "cost": str(a.cost),
                "auto_renew": a.auto_renew,
                "status": a.status,
                "shown_status": shown_status(a, due, days, on),
                "days_left": None if due is None else (due - on).days,
                "secret_vault": a.secret_vault,
                "secret_holders": a.secret_holders,
                "secret_ref_set": bool(a.secret_ref),
                "backup_owner": a.backup_owner,
                "backup_location": a.backup_location,
                "backup_frequency": a.backup_frequency,
                "last_restore_test": iso(a.last_restore_test),
                "last_restore_result": a.last_restore_result,
                "alert_days": a.alert_days,
                "alert_days_used": days,
                "notes": a.notes,
                "next_renewal": None
                if r is None
                else {
                    "id": str(r.id),
                    "ref": r.ref,
                    "due_date": iso(r.due_date),
                    "amount": str(r.amount),
                    "currency": r.currency,
                    "assignee": people.get(r.assignee_id),
                    "alerts_sent": r.alerts_sent,
                },
                "files": files.get(a.id, 0),
                "may_reveal": act and bool(a.secret_ref),
            }
        )
    return out


async def listing(
    session: AsyncSession, staff: Staff, f: dict[str, Any], limit: int = 200, offset: int = 0
) -> dict[str, Any]:
    staff.require(AREA)
    total = int(
        await session.scalar(
            select(func.count()).select_from(_filters(select(TechAsset.id), f).subquery())
        )
        or 0
    )
    q = _filters(select(TechAsset), f).order_by(TechAsset.name)
    if limit:
        q = q.limit(min(max(limit, 1), 1000)).offset(max(offset, 0))
    rows_ = await _shape(session, staff, list(await session.scalars(q)))
    if f.get("shown") in ("due", "overdue", "active"):
        rows_ = [r for r in rows_ if r["shown_status"] == f["shown"]]
    return {"total": total, "rows": rows_}


async def asset(session: AsyncSession, staff: Staff, asset_id: Any) -> dict[str, Any]:
    staff.require(AREA)
    a = await session.get(TechAsset, as_uuid(asset_id, "Asset"))
    if a is None:
        raise AppError("CC_NOT_FOUND", "Asset not found.", status_code=404)
    await session.refresh(a)
    d = (await _shape(session, staff, [a]))[0]
    rens = list(
        await session.scalars(
            select(TechRenewal)
            .where(TechRenewal.asset_id == a.id)
            .order_by(TechRenewal.due_date.desc())
        )
    )
    people = await users(session, {r.assignee_id for r in rens} | {r.done_by for r in rens})
    exps = dict(
        (
            await session.execute(
                select(Expense.id, Expense.ref).where(
                    Expense.id.in_({r.expense_id for r in rens if r.expense_id} or {uuid.uuid4()})
                )
            )
        ).all()
    )
    d["renewals"] = [
        {
            "id": str(r.id),
            "ref": r.ref,
            "due_date": iso(r.due_date),
            "amount": str(r.amount),
            "currency": r.currency,
            "status": r.status,
            "assignee": people.get(r.assignee_id),
            "done_at": iso(r.done_at),
            "done_by": people.get(r.done_by),
            "new_end_date": iso(r.new_end_date),
            "cancel_reason": r.cancel_reason,
            "expense": {"id": str(r.expense_id), "ref": exps.get(r.expense_id)}
            if r.expense_id
            else None,
            "alerts_sent": r.alerts_sent,
            "note": r.note,
        }
        for r in rens
    ]
    d["files"] = await rec_files.files_of(session, staff, "asset", a.id)
    # asset -> its rights and their documents (LNK): for who sees the rights section
    d["rights"] = (
        [
            {
                "id": str(r.id),
                "ref": r.ref,
                "title": r.title,
                "right_type": r.right_type,
                "status": r.status,
            }  # noqa: E501
            for r in await session.scalars(
                select(RightsRecord).where(RightsRecord.asset_id == a.id).order_by(RightsRecord.ref)
            )
        ]
        if staff.can_view("rights")
        else None
    )
    d["history"] = await rec_expenses.history(session, "cc_asset", a.id)
    d["may"] = {"edit": staff.can_act(AREA), "record_expense": staff.can_act("costs")}
    return d


async def renewals(session: AsyncSession, staff: Staff, f: dict[str, Any]) -> dict[str, Any]:
    """Upcoming and overdue renewals (AST-7): open ones due within ``days`` (default 90) and every
    overdue one, soonest first."""
    staff.require(AREA)
    on = today()
    try:
        within = min(max(int(f.get("days") or 90), 1), 3660)
    except ValueError:
        within = 90
    q = (
        select(TechRenewal, TechAsset)
        .join(TechAsset, TechAsset.id == TechRenewal.asset_id)
        .where(
            TechRenewal.status == "upcoming", TechRenewal.due_date <= on + dt.timedelta(days=within)
        )
        .order_by(TechRenewal.due_date)
    )
    if f.get("assignee"):
        q = q.where(TechRenewal.assignee_id == as_uuid(f["assignee"], "Assignee"))
    found = (await session.execute(q)).all()
    people = await users(session, {r.assignee_id for r, _a in found})
    out = []
    for r, a in found:
        out.append(
            {
                "id": str(r.id),
                "ref": r.ref,
                "asset": {
                    "id": str(a.id),
                    "ref": a.ref,
                    "name": a.name,
                    "criticality": a.criticality,
                    "auto_renew": a.auto_renew,
                },
                "due_date": iso(r.due_date),
                "days_left": (r.due_date - on).days,
                "overdue": r.due_date < on,
                "amount": str(r.amount),
                "currency": r.currency,
                "assignee": people.get(r.assignee_id),
                "alerts_sent": r.alerts_sent,
            }
        )
    return {"within_days": within, "overdue": sum(1 for x in out if x["overdue"]), "rows": out}


async def commitments(session: AsyncSession, staff: Staff) -> dict[str, Any]:
    """The monthly and yearly technical commitments of active assets in USD at the latest rate
    (AST-7); usage-based, one-off and free ones are counted apart, and those without a rate."""
    staff.require(AREA)
    on = today()
    found = list(await session.scalars(select(TechAsset).where(TechAsset.status == "active")))
    lists = await names(session, {a.category_id for a in found})
    monthly = yearly = ZERO
    by_cat: dict[str, dict[str, Any]] = {}
    no_rate: list[str] = []
    other: list[dict[str, Any]] = []
    for a in found:
        per = PER_YEAR.get(a.billing_cycle)
        if per is None:
            if a.billing_cycle != "free":
                other.append(
                    {
                        "ref": a.ref,
                        "name": a.name,
                        "billing_cycle": a.billing_cycle,
                        "cost": str(a.cost),
                        "currency": a.currency,
                    }
                )
            continue
        rate = await rate_for(session, a.currency, on)
        if rate is None:
            no_rate.append(a.ref)
            continue
        y = (decimal.Decimal(a.cost) * per * rate[0]).quantize(CENT)
        yearly += y
        monthly += (y / 12).quantize(CENT)
        cat = lists.get(a.category_id) or {"name": "Not set", "name_ar": "غير محدد", "id": None}
        g = by_cat.setdefault(cat["name"], {"category": cat, "yearly_usd": ZERO, "assets": 0})
        g["yearly_usd"] += y
        g["assets"] += 1
    return {
        "currency": "USD",
        "monthly_usd": str(monthly.quantize(CENT)),
        "yearly_usd": str(yearly.quantize(CENT)),
        "by_category": sorted(
            (
                {
                    **g,
                    "yearly_usd": str(g["yearly_usd"]),
                    "monthly_usd": str((g["yearly_usd"] / 12).quantize(CENT)),
                }
                for g in by_cat.values()
            ),
            key=lambda g: decimal.Decimal(g["yearly_usd"]),
            reverse=True,
        ),
        "without_rate": no_rate,
        "not_periodic": other,
    }


# --- alerts (AST-6) -------------------------------------------------------------------------- #
async def _tech_people(session: AsyncSession) -> list[uuid.UUID]:
    """Who hears of a renewal nobody was assigned: every member of staff who acts on technology."""
    from app.models import StaffMember, StaffRoleArea, UserRole
    from app.models.base import AppRole
    from app.models.identity import User

    roles = select(StaffRoleArea.role_key).where(
        StaffRoleArea.area == AREA, StaffRoleArea.access == "act"
    )
    ids = set(
        (
            await session.scalars(
                select(StaffMember.user_id).where(StaffMember.role_key.in_(roles))
            )
        ).all()
    )
    if not ids:
        ids = set(
            (
                await session.scalars(
                    select(UserRole.user_id).where(UserRole.role == AppRole.admin)
                )
            ).all()
        )
    open_ = await session.scalars(
        select(User.id).where(User.id.in_(ids or {uuid.uuid4()}), User.closed_at.is_(None))
    )
    return list(open_.all())


async def run_alerts(session: AsyncSession, on: dt.date) -> int:
    """Tell the assignee (else the asset's owner, else whoever acts on technology) when an open
    renewal reaches one of its alert days, and once when it is overdue. A renewal reaching several
    days at once (entered late) gets one alert. Returns how many alerts went out."""
    from app.core.config import get_settings
    from app.services import notification_service

    default_days = await alert_days(session)
    sent = 0
    link = get_settings().app_base_url.rstrip("/") + "/control-center/records/assets"
    found = (
        await session.execute(
            select(TechRenewal, TechAsset)
            .join(TechAsset, TechAsset.id == TechRenewal.asset_id)
            .where(TechRenewal.status == "upcoming", TechAsset.status != "cancelled")
            .with_for_update(of=TechRenewal)
        )
    ).all()
    everyone: list[uuid.UUID] | None = None
    for r, a in found:
        left = (r.due_date - on).days
        marks = {str(x.get("mark")) for x in (r.alerts_sent or [])}
        days = sorted(a.alert_days or default_days)
        if left < 0:
            new = ["overdue"] if "overdue" not in marks else []
        else:
            new = [str(d) for d in days if left <= d and str(d) not in marks]
        if not new:
            continue
        who = [r.assignee_id] if r.assignee_id else [a.owner_id] if a.owner_id else None
        if who is None:
            if everyone is None:
                everyone = await _tech_people(session)
            who = everyone
        if left < 0:
            title = f"Overdue renewal: {a.name}"
            message = (
                f"{a.ref} {a.name} was due for renewal on {r.due_date.isoformat()} "
                f"({-left} days ago)."
            )
        else:
            title = f"Renewal due in {left} days: {a.name}"
            renews = "renews automatically" if a.auto_renew else "does not renew automatically"
            message = (
                f"{a.ref} {a.name} is due for renewal on {r.due_date.isoformat()}: "
                f"{r.amount} {r.currency}, {renews}."
            )
        for uid in who:
            await notification_service.notify(
                session,
                user_id=uid,
                type="cc_renewal_due",
                title=title,
                message=message,
                email_category="cc_records",
                email_subject=title,
                email_body=f"{message}\n\n{link}",
            )
        r.alerts_sent = [
            *(r.alerts_sent or []),
            *({"mark": m, "on": on.isoformat(), "to": len(who)} for m in new),
        ]
        sent += 1
    await session.flush()
    return sent


# --- the starting register ------------------------------------------------------------------- #
PREFILL = (
    ("capimaxpropshare.com", "domain", None, "critical"),
    ("Production server (Hostinger VPS)", "vps", None, "critical"),
    ("PostgreSQL database", "database", None, "critical"),
    ("File storage", "storage", None, "high"),
    ("Backups", "backup", None, "critical"),
    ("Email sending", "email", None, "high"),
    ("Stripe account", "software", "Stripe", "critical"),
    ("NOWPayments account", "software", "NOWPayments", "high"),
    ("Sumsub account", "software", "Sumsub", "critical"),
    ("PayPal account", "software", "PayPal", "medium"),
    ("AI assistant (n8n)", "ai", None, "medium"),
    ("TLS certificate", "certificate", None, "critical"),
)


async def prefill(session: AsyncSession, staff: Staff, ip: str | None) -> dict[str, Any]:
    """Add the assets the platform is known to run on, by name only (dates, costs and owners are
    filled in by the team); one already there by that name is left alone."""
    staff.require(AREA, act=True)
    have = {n.lower() for n in (await session.scalars(select(TechAsset.name))).all()}
    cats = dict(
        (
            await session.execute(
                select(CcList.key, CcList.id).where(CcList.kind == "asset_category")
            )
        ).all()
    )
    provs = {p.name: p.id for p in await session.scalars(select(Provider))}
    added = []
    for name, cat, prov, crit in PREFILL:
        if name.lower() in have:
            continue
        a = TechAsset(
            name=name,
            category_id=cats.get(cat),
            provider_id=provs.get(prov) if prov else None,
            criticality=crit,
            status="active",
            currency="USD",
            cost=ZERO,
            billing_cycle="yearly",
            platform_ids=[],
            created_by=staff.user_id,
            notes="Added from the starting list: fill in the dates, cost and owner.",
        )
        session.add(a)
        await session.flush()
        added.append(a.ref)
    if added:
        await write_audit(
            session,
            action="cc.assets_prefilled",
            entity_type="cc_asset",
            actor_id=staff.user_id,
            after={"added": added},
            ip=ip,
        )
    return {"added": len(added), "refs": added}


# --- downloads ------------------------------------------------------------------------------- #
HEADER = [
    "Reference",
    "Name",
    "Category",
    "Provider",
    "Platforms",
    "Importance",
    "Legal entity",
    "Responsible",
    "Administrators",
    "Subscription / contract no.",
    "Start date",
    "End date",
    "Renewal date",
    "Billing cycle",
    "Currency",
    "Cost",
    "Auto renewal",
    "Status",
    "Days left",
    "Next renewal",
    "Assignee",
    "Secrets kept in",
    "May open the secrets",
    "Backup owner",
    "Backup location",
    "Backup frequency",
    "Last restore test",
    "Restore result",
    "Documents",
]


def csv_rows(found: list[dict[str, Any]]) -> list[list[Any]]:
    def nm(x: Any) -> Any:
        return x.get("name") if isinstance(x, dict) else x

    return [
        [
            r["ref"],
            r["name"],
            nm(r["category"]),
            nm(r["provider"]),
            ", ".join(p["name"] for p in r["platforms"]),
            r["criticality"],
            nm(r["entity"]),
            (r["owner"] or {}).get("email"),
            r["administrators"],
            r["subscription_no"],
            r["start_date"],
            r["end_date"],
            r["renewal_date"],
            r["billing_cycle"],
            r["currency"],
            r["cost"],
            "yes" if r["auto_renew"] else "no",
            r["shown_status"],
            r["days_left"],
            (r["next_renewal"] or {}).get("due_date"),
            ((r["next_renewal"] or {}).get("assignee") or {}).get("email"),
            r["secret_vault"],
            r["secret_holders"],
            r["backup_owner"],
            r["backup_location"],
            r["backup_frequency"],
            r["last_restore_test"],
            r["last_restore_result"],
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
    data = await listing(session, staff, f, limit=0)
    check_size(len(data["rows"]))
    return await csv_download(
        session,
        staff,
        list_key="records_assets",
        title="Technical assets and services",
        entity_type="cc_asset",
        filters_text=rec_expenses.filters_text(f),
        header=HEADER,
        rows=csv_rows(data["rows"]),
        ip=ip,
    )


RENEWAL_HEADER = [
    "Renewal",
    "Asset",
    "Name",
    "Importance",
    "Due date",
    "Days left",
    "Overdue",
    "Amount",
    "Currency",
    "Auto renewal",
    "Assignee",
    "Alerts sent",
]


async def export_renewals(
    session: AsyncSession, staff: Staff, f: dict[str, Any], ip: str | None
) -> tuple[bytes, str]:
    from app.services.control.export import csv_download

    staff.require_export(AREA)
    data = await renewals(session, staff, f)
    rows_ = [
        [
            r["ref"],
            r["asset"]["ref"],
            r["asset"]["name"],
            r["asset"]["criticality"],
            r["due_date"],
            r["days_left"],
            "yes" if r["overdue"] else "no",
            r["amount"],
            r["currency"],
            "yes" if r["asset"]["auto_renew"] else "no",
            (r["assignee"] or {}).get("email"),
            " ".join(str(x.get("mark")) for x in r["alerts_sent"]),
        ]
        for r in data["rows"]
    ]
    return await csv_download(
        session,
        staff,
        list_key="records_renewals",
        title=f"Renewals due within {data['within_days']} days and overdue",
        entity_type="cc_asset",
        filters_text=rec_expenses.filters_text(f),
        header=RENEWAL_HEADER,
        rows=rows_,
        ip=ip,
    )
