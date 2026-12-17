"""Service providers and what was agreed with them (FEE-1, FEE-2, AST-2).

A provider (PRV-) has its services, the account held with it, the platform and legal entity that
bear its cost, its contact and management link, and the platform revenue lines its cost is set
against in the fee report (FEE-7). Its rates say how it charges (per transaction, per
verification, by usage, monthly, yearly or once) and from which date; a new rate for the same
service closes the one before it on the day before.
"""

from __future__ import annotations

import datetime as dt
import decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import write_audit
from app.core.errors import AppError
from app.models import Provider, ProviderFee, ProviderRate
from app.services.control import rec_files
from app.services.control.access import PERSONAL, Staff
from app.services.control.rec_common import (
    as_uuid,
    choice,
    currency,
    day,
    iso,
    list_id,
    names,
    required,
    text,
)

AREA = "costs"
BASES = ("transaction", "verification", "usage", "monthly", "yearly", "one_time")
# the platform revenue lines (fee_kind of platform_revenue_entries) a cost can be set against
REVENUE_KINDS = (
    "purchase_fee",
    "installment_fee",
    "secondary_market_fee",
    "liquidity_fee",
    "transfer_fee",
    "gift_fee",
    "family_transfer_fee",
    "withdrawal_fee",
    "management_fee",
    "other_fee",
)
_FIELDS = (
    "name",
    "services",
    "category_id",
    "account_ref",
    "platform_id",
    "entity_id",
    "contact_name",
    "contact_email",
    "contact_phone",
    "admin_url",
    "revenue_kinds",
    "notes",
    "active",
)


def _url(value: Any) -> str | None:
    s = text(value, 500)
    if s and not s.lower().startswith(("https://", "http://")):
        raise AppError("CC_BAD_URL", "A link starts with https://", status_code=422)
    return s


async def _apply(session: AsyncSession, row: Provider, body: dict[str, Any]) -> None:
    if "name" in body:
        row.name = required(body.get("name"), "Provider name", 200)
    if "services" in body:
        row.services = text(body.get("services"), 500)
    if "category_id" in body:
        row.category_id = await list_id(
            session, "service_category", body.get("category_id"), "Category", keep=row.category_id
        )
    if "account_ref" in body:
        row.account_ref = text(body.get("account_ref"), 200)
    if "platform_id" in body:
        row.platform_id = await list_id(
            session, "platform", body.get("platform_id"), "Platform", keep=row.platform_id
        )
    if "entity_id" in body:
        row.entity_id = await list_id(
            session, "entity", body.get("entity_id"), "Legal entity", keep=row.entity_id
        )
    for f in ("contact_name", "contact_phone"):
        if f in body:
            setattr(row, f, text(body.get(f), 200))
    if "contact_email" in body:
        email = text(body.get("contact_email"), 320)
        if email and "@" not in email:
            raise AppError(
                "CC_BAD_EMAIL", "The contact email is not an email address.", status_code=422
            )
        row.contact_email = email
    if "admin_url" in body:
        row.admin_url = _url(body.get("admin_url"))
    if "revenue_kinds" in body:
        kinds = body.get("revenue_kinds") or []
        if not isinstance(kinds, list) or any(k not in REVENUE_KINDS for k in kinds):
            raise AppError(
                "CC_BAD_CHOICE", "Revenue lines: pick from the given values.", status_code=422
            )
        row.revenue_kinds = sorted(set(kinds))
    if "notes" in body:
        row.notes = text(body.get("notes"), 4000)
    if "active" in body:
        row.active = bool(body["active"])


def _snapshot(row: Provider) -> dict[str, Any]:
    return {f: iso(getattr(row, f)) for f in _FIELDS}


async def provider_dict(
    session: AsyncSession, staff: Staff, row: Provider, lists: dict | None = None
) -> dict[str, Any]:
    lists = (
        lists
        if lists is not None
        else await names(session, {row.category_id, row.platform_id, row.entity_id})
    )
    return {
        "id": str(row.id),
        "ref": row.ref,
        "name": row.name,
        "services": row.services,
        "category": lists.get(row.category_id),
        "account_ref": row.account_ref,
        "platform": lists.get(row.platform_id),
        "entity": lists.get(row.entity_id),
        "contact_name": staff.show(row.contact_name, PERSONAL),
        "contact_email": staff.show(row.contact_email, PERSONAL, "email"),
        "contact_phone": staff.show(row.contact_phone, PERSONAL, "phone"),
        "admin_url": row.admin_url,
        "revenue_kinds": row.revenue_kinds or [],
        "notes": row.notes,
        "active": row.active,
        "created_at": iso(row.created_at),
    }


async def providers(
    session: AsyncSession, staff: Staff, *, include_inactive: bool = True
) -> list[dict[str, Any]]:
    if not any(staff.can_view(a) for a in ("costs", "tech", "rights")):
        staff.require(AREA)
    q = select(Provider).order_by(Provider.name)
    if not include_inactive:
        q = q.where(Provider.active)
    rows = list(await session.scalars(q))
    lists = await names(
        session, {i for r in rows for i in (r.category_id, r.platform_id, r.entity_id)}
    )
    fees = dict(
        (
            await session.execute(
                select(ProviderFee.provider_id, func.count())
                .where(ProviderFee.void_reason.is_(None))
                .group_by(ProviderFee.provider_id)
            )
        ).all()
    )
    out = []
    for r in rows:
        d = await provider_dict(session, staff, r, lists)
        d["fees"] = int(fees.get(r.id, 0))
        out.append(d)
    return out


async def provider(session: AsyncSession, staff: Staff, provider_id: Any) -> dict[str, Any]:
    staff.require(AREA)
    row = await session.get(Provider, as_uuid(provider_id, "Provider"))
    if row is None:
        raise AppError("CC_NOT_FOUND", "Provider not found.", status_code=404)
    d = await provider_dict(session, staff, row)
    d["rates"] = await rates(session, row.id)
    d["files"] = await rec_files.files_of(session, staff, "provider", row.id)
    return d


async def create(
    session: AsyncSession, staff: Staff, body: dict[str, Any], ip: str | None
) -> dict[str, Any]:
    staff.require(AREA, act=True)
    row = Provider(created_by=staff.user_id)
    await _apply(session, row, {"name": body.get("name"), **body})
    session.add(row)
    try:
        async with session.begin_nested():
            await session.flush()
    except IntegrityError:
        raise AppError(
            "CC_PROVIDER_EXISTS", "There is already a provider with this name.", status_code=409
        ) from None
    await write_audit(
        session,
        action="cc.provider_added",
        entity_type="cc_provider",
        entity_id=str(row.id),
        actor_id=staff.user_id,
        after=_snapshot(row),
        ip=ip,
    )
    return await provider_dict(session, staff, row)


async def update(
    session: AsyncSession, staff: Staff, provider_id: Any, body: dict[str, Any], ip: str | None
) -> dict[str, Any]:
    staff.require(AREA, act=True)
    row = await session.get(Provider, as_uuid(provider_id, "Provider"), with_for_update=True)
    if row is None:
        raise AppError("CC_NOT_FOUND", "Provider not found.", status_code=404)
    before = _snapshot(row)
    await _apply(session, row, body)
    after = _snapshot(row)
    if after == before:
        return await provider_dict(session, staff, row)
    row.updated_at = dt.datetime.now(dt.UTC)
    try:
        async with session.begin_nested():
            await session.flush()
    except IntegrityError:
        raise AppError(
            "CC_PROVIDER_EXISTS", "There is already a provider with this name.", status_code=409
        ) from None
    changed = {k for k in after if after[k] != before[k]}
    await write_audit(
        session,
        action="cc.provider_changed",
        entity_type="cc_provider",
        entity_id=str(row.id),
        actor_id=staff.user_id,
        before={k: before[k] for k in changed},
        after={k: after[k] for k in changed},
        ip=ip,
    )
    return await provider_dict(session, staff, row)


# --- rates ----------------------------------------------------------------------------------- #
def rate_dict(r: ProviderRate) -> dict[str, Any]:
    return {
        "id": str(r.id),
        "service": r.service,
        "basis": r.basis,
        "currency": r.currency,
        "price": str(r.price),
        "percent": None if r.percent is None else str(r.percent),
        "effective_from": iso(r.effective_from),
        "effective_to": iso(r.effective_to),
        "note": r.note,
    }


async def rates(session: AsyncSession, provider_id: Any) -> list[dict[str, Any]]:
    rows = await session.scalars(
        select(ProviderRate)
        .where(ProviderRate.provider_id == provider_id)
        .order_by(ProviderRate.service, ProviderRate.effective_from.desc())
    )
    return [rate_dict(r) for r in rows]


def _number(value: Any, what: str, places: str, *, allow_none: bool) -> decimal.Decimal | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        if allow_none:
            return None
        raise AppError("CC_MISSING", f"{what} is required.", status_code=422)
    try:
        d = decimal.Decimal(str(value).replace(",", "").strip())
    except decimal.InvalidOperation:
        raise AppError("CC_BAD_AMOUNT", f"{what} is not a number.", status_code=422) from None
    if not d.is_finite() or d < 0 or d >= decimal.Decimal("1e12"):
        raise AppError("CC_BAD_AMOUNT", f"{what} is not a number.", status_code=422)
    return d.quantize(decimal.Decimal(places))


async def add_rate(
    session: AsyncSession, staff: Staff, provider_id: Any, body: dict[str, Any], ip: str | None
) -> dict[str, Any]:
    staff.require(AREA, act=True)
    prov = await session.get(Provider, as_uuid(provider_id, "Provider"), with_for_update=True)
    if prov is None:
        raise AppError("CC_NOT_FOUND", "Provider not found.", status_code=404)
    service = required(body.get("service"), "Service", 200)
    basis = choice(body.get("basis"), BASES, "Charged")
    start = day(body.get("effective_from"), "Applies from", allow_none=False)
    assert start is not None
    end = day(body.get("effective_to"), "Applies until")
    if end is not None and end < start:
        raise AppError("CC_BAD_DATE", "A rate ends on or after the day it starts.", status_code=422)
    price = _number(body.get("price") or "0", "Price", "0.0001", allow_none=False)
    percent = _number(body.get("percent"), "Percent", "0.0001", allow_none=True)
    if percent is not None and percent > 100:
        raise AppError("CC_BAD_AMOUNT", "A percent is at most 100.", status_code=422)
    if not price and not percent:
        raise AppError("CC_MISSING", "Give a price or a percent.", status_code=422)
    # the rate in force for this service until now ends the day before
    prior = (
        await session.scalars(
            select(ProviderRate).where(
                ProviderRate.provider_id == prov.id,
                func.lower(ProviderRate.service) == service.lower(),
                ProviderRate.effective_from < start,
                (ProviderRate.effective_to.is_(None)) | (ProviderRate.effective_to >= start),
            )
        )
    ).all()
    closed = []
    for p in prior:
        p.effective_to = start - dt.timedelta(days=1)
        closed.append(str(p.id))
    clash = await session.scalar(
        select(func.count())
        .select_from(ProviderRate)
        .where(
            ProviderRate.provider_id == prov.id,
            func.lower(ProviderRate.service) == service.lower(),
            ProviderRate.effective_from == start,
        )
    )
    if clash:
        raise AppError(
            "CC_RATE_EXISTS", "This service already has a rate from that day.", status_code=409
        )
    row = ProviderRate(
        provider_id=prov.id,
        service=service,
        basis=basis,
        currency=currency(body.get("currency")),
        price=price,
        percent=percent,
        effective_from=start,
        effective_to=end,
        note=text(body.get("note"), 1000),
        created_by=staff.user_id,
    )
    session.add(row)
    await session.flush()
    await write_audit(
        session,
        action="cc.provider_rate_added",
        entity_type="cc_provider",
        entity_id=str(prov.id),
        actor_id=staff.user_id,
        after={**rate_dict(row), "closed": closed},
        ip=ip,
    )
    return rate_dict(row)


async def rate_on(
    session: AsyncSession, provider_id: Any, basis: str, on: dt.date
) -> ProviderRate | None:
    """The provider's rate of this basis in force on ``on`` (the latest start if several)."""
    return (
        await session.scalars(
            select(ProviderRate)
            .where(
                ProviderRate.provider_id == provider_id,
                ProviderRate.basis == basis,
                ProviderRate.effective_from <= on,
                (ProviderRate.effective_to.is_(None)) | (ProviderRate.effective_to >= on),
            )
            .order_by(ProviderRate.effective_from.desc())
            .limit(1)
        )
    ).first()


async def by_name(session: AsyncSession, name: str) -> Provider | None:
    return (
        await session.scalars(select(Provider).where(func.lower(Provider.name) == name.lower()))
    ).first()
