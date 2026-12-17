"""What the records sections share (client letter 2026-12-15, R0): settings, the lists staff
extend from the screen, exchange rates, and the small checks every form uses.

Lists (platforms, legal entities, departments, categories, payment methods) are named in English
and Arabic, so a screen is wholly in one language (LANG). An entry is never deleted: it is turned
off, and records that use it keep it.

Exchange rates are kept by finance (no outside source, LNK-3). A record in another currency is
converted at the latest rate on or before its own date; the rate and its date are written on the
record, so a later rate never changes a past figure. A record with no rate yet has no USD figure:
it is left out of USD totals and listed as incomplete.
"""

from __future__ import annotations

import datetime as dt
import decimal
import re
import uuid
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import write_audit
from app.core.errors import AppError
from app.models import CcList, CcSetting, FxRate, Property
from app.models.identity import User
from app.services.control.access import Staff

CENT = decimal.Decimal("0.01")
LIST_KINDS = (
    "platform",
    "entity",
    "department",
    "expense_category",
    "service_category",
    "asset_category",
    "payment_method",
)
# which area's people keep each list
LIST_AREA = {
    "platform": "costs",
    "entity": "costs",
    "department": "costs",
    "expense_category": "costs",
    "service_category": "costs",
    "payment_method": "costs",
    "asset_category": "tech",
}
SETTINGS = {
    # whoever entered an expense does not approve it
    "costs.separate_entry_approval": bool,
    # days before a renewal (or a right's expiry) when an alert is sent
    "tech.alert_days": list,
}
_CURRENCY = re.compile(r"^[A-Z]{3}$")


# --- small checks ---------------------------------------------------------------------------- #
def text(value: Any, limit: int = 500) -> str | None:
    """A trimmed text, or None when empty; refused past ``limit`` characters."""
    if value is None:
        return None
    s = " ".join(str(value).split()) if limit <= 500 else str(value).strip()
    if not s:
        return None
    if len(s) > limit:
        raise AppError(
            "CC_TOO_LONG", f"A value is longer than {limit} characters.", status_code=422
        )
    return s


def required(value: Any, what: str, limit: int = 500) -> str:
    s = text(value, limit)
    if s is None:
        raise AppError(
            "CC_MISSING", f"{what} is required.", status_code=422, details={"field": what}
        )
    return s


def money(
    value: Any, what: str, *, signed: bool = False, allow_none: bool = False
) -> decimal.Decimal | None:
    """An amount to the cent; refused when not a number, negative (unless ``signed``) or huge."""
    if value is None or (isinstance(value, str) and not value.strip()):
        if allow_none:
            return None
        raise AppError(
            "CC_MISSING", f"{what} is required.", status_code=422, details={"field": what}
        )
    try:
        d = decimal.Decimal(str(value).replace(",", "").strip())
    except decimal.InvalidOperation:
        raise AppError("CC_BAD_AMOUNT", f"{what} is not an amount.", status_code=422) from None
    if not d.is_finite() or abs(d) >= decimal.Decimal("1e15") or (d < 0 and not signed):
        raise AppError("CC_BAD_AMOUNT", f"{what} is not an amount.", status_code=422)
    return d.quantize(CENT, rounding=decimal.ROUND_HALF_UP)


def currency(value: Any) -> str:
    c = (str(value or "USD")).strip().upper()
    if not _CURRENCY.match(c):
        raise AppError(
            "CC_BAD_CURRENCY",
            "A currency is a three-letter code, like USD or EUR.",
            status_code=422,
        )
    return c


def day(value: Any, what: str, *, allow_none: bool = True) -> dt.date | None:
    if value is None or value == "":
        if allow_none:
            return None
        raise AppError(
            "CC_MISSING", f"{what} is required.", status_code=422, details={"field": what}
        )
    if isinstance(value, dt.date):
        return value
    try:
        return dt.date.fromisoformat(str(value)[:10])
    except ValueError:
        raise AppError("CC_BAD_DATE", f"{what} is not a date.", status_code=422) from None


def choice(value: Any, allowed: tuple[str, ...], what: str, default: str | None = None) -> str:
    v = value if value not in (None, "") else default
    if v not in allowed:
        raise AppError("CC_BAD_CHOICE", f"{what}: pick one of the given values.", status_code=422)
    return str(v)


def as_uuid(value: Any, what: str = "Record") -> uuid.UUID | None:
    if value in (None, ""):
        return None
    try:
        return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))
    except ValueError:
        raise AppError("CC_NOT_FOUND", f"{what} not found.", status_code=404) from None


def iso(v: Any) -> Any:
    if isinstance(v, (dt.date, dt.datetime)):
        return v.isoformat()
    if isinstance(v, decimal.Decimal):
        return str(v)
    if isinstance(v, uuid.UUID):
        return str(v)
    return v


def today() -> dt.date:
    return dt.datetime.now(dt.UTC).date()


# --- settings -------------------------------------------------------------------------------- #
async def setting(session: AsyncSession, key: str, default: Any = None) -> Any:
    value = await session.scalar(select(CcSetting.value).where(CcSetting.key == key))
    return default if value is None else value


async def settings_view(session: AsyncSession, staff: Staff) -> dict[str, Any]:
    if not any(staff.can_view(a) for a in ("costs", "tech", "rights")):
        staff.require("costs")
    return {
        "separate_entry_approval": bool(
            await setting(session, "costs.separate_entry_approval", True)
        ),
        "alert_days": await alert_days(session),
    }


async def alert_days(session: AsyncSession) -> list[int]:
    days = await setting(session, "tech.alert_days", [30, 15, 7])
    return clean_days(days)


def clean_days(days: Any) -> list[int]:
    if not isinstance(days, list):
        raise AppError("CC_BAD_DAYS", "Alert days are whole numbers of days.", status_code=422)
    out: set[int] = set()
    for d in days:
        try:
            n = int(d)
        except (TypeError, ValueError):
            raise AppError(
                "CC_BAD_DAYS", "Alert days are whole numbers of days.", status_code=422
            ) from None
        if n < 0 or n > 365:
            raise AppError("CC_BAD_DAYS", "Alert days are between 0 and 365.", status_code=422)
        out.add(n)
    if not out or len(out) > 6:
        raise AppError("CC_BAD_DAYS", "Give between one and six alert days.", status_code=422)
    return sorted(out, reverse=True)


async def update_settings(
    session: AsyncSession, staff: Staff, body: dict[str, Any], ip: str | None
) -> dict[str, Any]:
    changes: dict[str, Any] = {}
    if "separate_entry_approval" in body:
        staff.require("costs", act=True)
        if not staff.can_approve("costs"):
            staff.require_approve("costs")
        changes["costs.separate_entry_approval"] = bool(body["separate_entry_approval"])
    if "alert_days" in body:
        staff.require("tech", act=True)
        changes["tech.alert_days"] = clean_days(body["alert_days"])
    before: dict[str, Any] = {}
    for key, value in changes.items():
        row = await session.get(CcSetting, key, with_for_update=True)
        before[key] = None if row is None else row.value
        if row is None:
            row = CcSetting(key=key, value=value)
            session.add(row)
        row.value, row.updated_by, row.updated_at = value, staff.user_id, func.now()
    if changes:
        await write_audit(
            session,
            action="cc.records_settings_changed",
            entity_type="cc_settings",
            actor_id=staff.user_id,
            before=before,
            after=changes,
            ip=ip,
        )
    return await settings_view(session, staff)


# --- lists ----------------------------------------------------------------------------------- #
def list_dict(row: CcList) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "kind": row.kind,
        "key": row.key,
        "name": row.name,
        "name_ar": row.name_ar,
        "active": row.active,
    }


async def lists(session: AsyncSession, staff: Staff) -> dict[str, list[dict[str, Any]]]:
    """Every list, by kind, for the forms and the filters (inactive entries included, marked)."""
    if not any(staff.can_view(a) for a in ("costs", "tech", "rights")):
        staff.require("costs")
    out: dict[str, list[dict[str, Any]]] = {k: [] for k in LIST_KINDS}
    for row in await session.scalars(
        select(CcList).order_by(CcList.kind, CcList.sort, CcList.name)
    ):
        out.setdefault(row.kind, []).append(list_dict(row))
    return out


async def add_list_entry(
    session: AsyncSession, staff: Staff, body: dict[str, Any], ip: str | None
) -> dict[str, Any]:
    kind = choice(body.get("kind"), LIST_KINDS, "List")
    staff.require(LIST_AREA[kind], act=True)
    name = required(body.get("name"), "English name", 120)
    name_ar = required(body.get("name_ar"), "Arabic name", 120)
    sort = await session.scalar(
        select(func.coalesce(func.max(CcList.sort), 0)).where(CcList.kind == kind)
    )
    row = CcList(kind=kind, name=name, name_ar=name_ar, sort=int(sort or 0) + 1)
    session.add(row)
    try:
        async with session.begin_nested():
            await session.flush()
    except IntegrityError:
        raise AppError(
            "CC_LIST_EXISTS", "This list already has an entry with this name.", status_code=409
        ) from None
    await write_audit(
        session,
        action="cc.list_entry_added",
        entity_type="cc_list",
        entity_id=str(row.id),
        actor_id=staff.user_id,
        after=list_dict(row),
        ip=ip,
    )
    return list_dict(row)


async def update_list_entry(
    session: AsyncSession, staff: Staff, entry_id: str, body: dict[str, Any], ip: str | None
) -> dict[str, Any]:
    row = await session.get(CcList, as_uuid(entry_id, "List entry"), with_for_update=True)
    if row is None:
        raise AppError("CC_NOT_FOUND", "List entry not found.", status_code=404)
    staff.require(LIST_AREA[row.kind], act=True)
    before = list_dict(row)
    if "name" in body:
        row.name = required(body.get("name"), "English name", 120)
    if "name_ar" in body:
        row.name_ar = required(body.get("name_ar"), "Arabic name", 120)
    if "active" in body:
        row.active = bool(body["active"])
    if list_dict(row) == before:
        return before
    try:
        async with session.begin_nested():
            await session.flush()
    except IntegrityError:
        raise AppError(
            "CC_LIST_EXISTS", "This list already has an entry with this name.", status_code=409
        ) from None
    await write_audit(
        session,
        action="cc.list_entry_changed",
        entity_type="cc_list",
        entity_id=str(row.id),
        actor_id=staff.user_id,
        before=before,
        after=list_dict(row),
        ip=ip,
    )
    return list_dict(row)


async def list_id(
    session: AsyncSession, kind: str, value: Any, what: str, *, keep: uuid.UUID | None = None
) -> uuid.UUID | None:
    """A list entry of this kind, by id; an inactive one only if the record already has it."""
    entry = as_uuid(value, what)
    if entry is None:
        return None
    row = await session.get(CcList, entry)
    if row is None or row.kind != kind or (not row.active and entry != keep):
        raise AppError("CC_BAD_CHOICE", f"{what}: pick one of the list's entries.", status_code=422)
    return entry


async def names(
    session: AsyncSession, ids: set[uuid.UUID | None]
) -> dict[uuid.UUID, dict[str, str]]:
    """List entries by id: {"name", "name_ar"}."""
    wanted = {i for i in ids if i}
    if not wanted:
        return {}
    rows = await session.execute(
        select(CcList.id, CcList.name, CcList.name_ar).where(CcList.id.in_(wanted))
    )
    return {r.id: {"id": str(r.id), "name": r.name, "name_ar": r.name_ar} for r in rows.all()}


async def users(
    session: AsyncSession, ids: set[uuid.UUID | None]
) -> dict[uuid.UUID, dict[str, Any]]:
    """Staff named on a record: their name and email (staff, never masked here)."""
    wanted = {i for i in ids if i}
    if not wanted:
        return {}
    rows = await session.execute(
        select(User.id, User.full_name, User.email).where(User.id.in_(wanted))
    )
    return {r.id: {"id": str(r.id), "name": r.full_name, "email": r.email} for r in rows.all()}


async def staff_user(session: AsyncSession, value: Any, what: str) -> uuid.UUID | None:
    """A person picked as responsible or assignee: an open account that holds a staff role."""
    from app.services.control.access import staff_roles_of

    uid = as_uuid(value, what)
    if uid is None:
        return None
    found = await session.scalar(select(User.id).where(User.id == uid, User.closed_at.is_(None)))
    if found is None or not await staff_roles_of(session, uid):
        raise AppError("CC_BAD_CHOICE", f"{what}: pick a member of staff.", status_code=422)
    return uid


async def staff_people(session: AsyncSession, staff: Staff) -> list[dict[str, Any]]:
    """Staff who can be named responsible or assignee (the platform admins and every grant)."""
    from app.models import StaffMember, UserRole
    from app.models.base import AppRole

    if not any(staff.can_view(a) for a in ("costs", "tech", "rights")):
        staff.require("tech")
    ids = set(
        (
            await session.scalars(select(UserRole.user_id).where(UserRole.role == AppRole.admin))
        ).all()
    ) | set((await session.scalars(select(StaffMember.user_id))).all())
    rows = await session.execute(
        select(User.id, User.full_name, User.email)
        .where(User.id.in_(ids), User.closed_at.is_(None))
        .order_by(User.email)
    )
    return [{"id": str(r.id), "name": r.full_name, "email": r.email} for r in rows.all()]


async def property_ref(session: AsyncSession, value: Any) -> uuid.UUID | None:
    pid = as_uuid(value, "Property")
    if pid is None:
        return None
    if await session.scalar(select(Property.id).where(Property.id == pid)) is None:
        raise AppError("CC_NOT_FOUND", "Property not found.", status_code=404)
    return pid


async def property_titles(
    session: AsyncSession, ids: set[uuid.UUID | None]
) -> dict[uuid.UUID, str]:
    wanted = {i for i in ids if i}
    if not wanted:
        return {}
    rows = await session.execute(select(Property.id, Property.title).where(Property.id.in_(wanted)))
    return {r.id: r.title for r in rows.all()}


# --- exchange rates -------------------------------------------------------------------------- #
def rate_dict(r: FxRate) -> dict[str, Any]:
    return {
        "id": str(r.id),
        "currency": r.currency,
        "rate_to_usd": str(r.rate_to_usd),
        "rate_date": r.rate_date.isoformat(),
        "source": r.source,
        "created_at": r.created_at.isoformat() if r.created_at else None,
    }


async def rates(session: AsyncSession, staff: Staff) -> list[dict[str, Any]]:
    staff.require("costs")
    rows = await session.scalars(
        select(FxRate).order_by(FxRate.rate_date.desc(), FxRate.currency).limit(500)
    )
    return [rate_dict(r) for r in rows]


async def add_rate(
    session: AsyncSession, staff: Staff, body: dict[str, Any], ip: str | None
) -> dict[str, Any]:
    staff.require("costs", act=True)
    code = currency(body.get("currency"))
    if code == "USD":
        raise AppError(
            "CC_BAD_CURRENCY", "USD is the report currency: its rate is always 1.", status_code=422
        )
    try:
        rate = decimal.Decimal(str(body.get("rate_to_usd", "")).replace(",", "").strip())
    except decimal.InvalidOperation:
        raise AppError(
            "CC_BAD_RATE", "The rate is how many USD one unit is worth.", status_code=422
        ) from None
    if not rate.is_finite() or rate <= 0 or rate >= 1_000_000:
        raise AppError(
            "CC_BAD_RATE", "The rate is how many USD one unit is worth.", status_code=422
        )
    on = day(body.get("rate_date"), "Rate date", allow_none=False)
    assert on is not None
    if on > today():
        raise AppError("CC_BAD_DATE", "A rate is for a day that has come.", status_code=422)
    row = FxRate(
        currency=code,
        rate_to_usd=rate.quantize(decimal.Decimal("0.00000001")),
        rate_date=on,
        source=text(body.get("source"), 200),
        created_by=staff.user_id,
    )
    session.add(row)
    try:
        async with session.begin_nested():
            await session.flush()
    except IntegrityError:
        raise AppError(
            "CC_RATE_EXISTS", "This currency already has a rate on that day.", status_code=409
        ) from None
    await write_audit(
        session,
        action="cc.fx_rate_added",
        entity_type="fx_rate",
        entity_id=str(row.id),
        actor_id=staff.user_id,
        after={"currency": code, "rate_to_usd": str(row.rate_to_usd), "rate_date": on.isoformat()},
        ip=ip,
    )
    return rate_dict(row)


async def rate_for(
    session: AsyncSession, code: str, on: dt.date
) -> tuple[decimal.Decimal, dt.date] | None:
    """USD per unit of ``code`` on ``on``: the latest rate kept on or before that day."""
    if code == "USD":
        return decimal.Decimal(1), on
    row = (
        await session.execute(
            select(FxRate.rate_to_usd, FxRate.rate_date)
            .where(FxRate.currency == code, FxRate.rate_date <= on)
            .order_by(FxRate.rate_date.desc())
            .limit(1)
        )
    ).first()
    return None if row is None else (row.rate_to_usd, row.rate_date)


async def convert(
    session: AsyncSession, record: Any, on: dt.date, *, rate: Any = None, rate_date: Any = None
) -> None:
    """Fill ``fx_rate`` / ``fx_date`` / ``total_usd`` on a record with ``currency`` and ``total``:
    a rate given on the form wins (with its date), else the kept rate for ``on``; none: empty."""
    if record.currency == "USD":
        record.fx_rate, record.fx_date = decimal.Decimal(1), on
    elif rate not in (None, ""):
        try:
            given = decimal.Decimal(str(rate).replace(",", "").strip())
        except decimal.InvalidOperation:
            raise AppError(
                "CC_BAD_RATE", "The rate is how many USD one unit is worth.", status_code=422
            ) from None
        if not given.is_finite() or given <= 0 or given >= 1_000_000:
            raise AppError(
                "CC_BAD_RATE", "The rate is how many USD one unit is worth.", status_code=422
            )
        record.fx_rate = given.quantize(decimal.Decimal("0.00000001"))
        record.fx_date = day(rate_date, "Rate date") or on
    else:
        found = await rate_for(session, record.currency, on)
        record.fx_rate, record.fx_date = found if found else (None, None)
    record.total_usd = (
        None
        if record.fx_rate is None
        else (decimal.Decimal(record.total) * record.fx_rate).quantize(
            CENT, rounding=decimal.ROUND_HALF_UP
        )
    )


def money_dict(r: Any) -> dict[str, Any]:
    return {
        "currency": r.currency,
        "amount": str(r.amount),
        "tax": str(r.tax),
        "total": str(r.total),
        "fx_rate": None if r.fx_rate is None else str(r.fx_rate),
        "fx_date": iso(r.fx_date),
        "total_usd": None if r.total_usd is None else str(r.total_usd),
    }


def period_filter(col: Any, start: dt.date | None, end: dt.date | None) -> Any:
    cond = []
    if start:
        cond.append(col >= start)
    if end:
        cond.append(col <= end)
    return and_(*cond) if cond else None


def like(cols: list[Any], q: str | None) -> Any:
    if not q or not q.strip():
        return None
    pattern = "%" + q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    return or_(*[c.ilike(pattern) for c in cols])
