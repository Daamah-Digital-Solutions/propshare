"""S-18 / S-20: the property list and its counts (P3-5, K-05 … K-08, K-11), and projects.

Every count is the length of a list the person can open, built from the same query with the
same filters, and each carries its definition (data dictionary, section 3; client answer Q-08):

* all          every listing, whatever its state
* contracted   K-07: published, funded or closed, with its SPV document on file
* published    shown on the site: active, funded or closed
* open         K-08: active with units still for sale
* sold_out     K-08: funded, every unit sold

The listing state (draft … closed) and the construction state (planned … ready) are two
different things and are counted apart (REQ-019). Units sold and investors are counted by the
property cards' own rule (``property_service.attach_live_investors``), so the list and the card
say the same. Test listings (``is_test`` or a sample, DF-02) are left out unless asked for.

An owner's submission is a listing once approved, as in the admin's Listings list
(``admin_owner.platform_listing_filter``): until then, or when declined, it is in the listing
submissions (S-23), not here.
"""

from __future__ import annotations

import decimal
import uuid
from typing import Any

from sqlalchemy import Select, and_, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models import Document, Property
from app.models.base import PropertyStatus
from app.models.developers import Project, SavedDeveloper
from app.services import property_service
from app.services.control.access import Staff
from app.services.control.export import check_size, csv_download
from app.services.control.sql import among

AREA = "properties"
PAGE_MAX = 200
OFFSET_MAX = 10_000
_CENT = decimal.Decimal("0.01")

STATUSES = tuple(s.value for s in PropertyStatus)
CONSTRUCTION = ("planned", "under_construction", "completed", "ready")
_PUBLISHED = (PropertyStatus.active, PropertyStatus.funded, PropertyStatus.closed)

# segment -> (count key, label, definition)
SEGMENTS: dict[str, tuple[str, str, str]] = {
    "all": ("K-05", "All listings", "Every listing, whatever its state."),
    "contracted": (
        "K-07",
        "Contracted",
        "Published, funded or closed, with the SPV document on file.",
    ),
    "published": ("K-05", "Published", "Shown on the site: active, funded or closed."),
    "open": ("K-08", "Open for purchase", "Active, with units still for sale."),
    "sold_out": ("K-08", "Sales complete", "Funded: every unit sold."),
}
STATUS_LABEL = {
    "draft": "Draft",
    "under_review": "Under review",
    "active": "Active",
    "funded": "Funded",
    "closed": "Closed",
}
CONSTRUCTION_LABEL = {
    "planned": "Planned",
    "under_construction": "Under construction",
    "completed": "Completed",
    "ready": "Ready",
}


def _is_test():
    """A test listing (DF-02): flagged, or a sample (JSON ``true`` only: no cast, so a stray
    value in ``content`` can never break a query)."""
    return or_(Property.is_test.is_(True), Property.content.contains({"sample": True}))


def _listed():
    """The platform's own listings in any state; an owner's only once approved and not
    declined (the admin's ``platform_listing_filter``)."""
    return or_(
        Property.owner_id.is_(None),
        and_(
            Property.status.in_(_PUBLISHED),
            func.coalesce(Property.review_outcome, "") != "declined",
        ),
    )


def is_test_listing(p: Property) -> bool:
    """The same rule in Python, for a row already loaded."""
    content = p.content if isinstance(p.content, dict) else {}
    return bool(p.is_test) or content.get("sample") is True


def _has_spv():
    return exists().where(Document.property_id == Property.id, Document.type == "spv")


_SEGMENT_COND = {
    "contracted": lambda: and_(Property.status.in_(_PUBLISHED), _has_spv()),
    "published": lambda: Property.status.in_(_PUBLISHED),
    "open": lambda: and_(Property.status == PropertyStatus.active, Property.available_units > 0),
    "sold_out": lambda: Property.status == PropertyStatus.funded,
}


def _uuid(value: str, what: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError as exc:
        raise AppError("CC_BAD_FILTER", f"Unknown {what}.", status_code=422) from exc


def _base(
    *,
    status: str | None = None,
    construction: str | None = None,
    country: str | None = None,
    developer: str | None = None,
    project: str | None = None,
    q: str | None = None,
    include_test: bool = False,
) -> Select:
    stmt = select(Property).where(_listed())
    if not include_test:
        stmt = stmt.where(~_is_test())
    if status:
        if status not in STATUSES:
            raise AppError("CC_BAD_FILTER", f"Unknown listing state: {status}.", status_code=422)
        stmt = stmt.where(Property.status == PropertyStatus(status))
    if construction:
        if construction not in CONSTRUCTION:
            raise AppError(
                "CC_BAD_FILTER", f"Unknown construction state: {construction}.", status_code=422
            )
        stmt = stmt.where(Property.construction_status == construction)
    if country:
        code = country.strip()
        stmt = stmt.where(
            Property.country.is_(None) if code.lower() == "none" else Property.country == code
        )
    if developer:
        stmt = stmt.where(
            Property.developer_id.is_(None)
            if developer == "none"
            else Property.developer_id == _uuid(developer, "developer")
        )
    if project:
        stmt = stmt.where(
            Property.project_id.is_(None)
            if project == "none"
            else Property.project_id == _uuid(project, "project")
        )
    if q:
        text = " ".join(q.split())[:100]
        try:
            stmt = stmt.where(Property.id == uuid.UUID(text))
        except ValueError:
            stmt = stmt.where(
                or_(
                    Property.title.icontains(text, autoescape=True),
                    Property.slug.icontains(text, autoescape=True),
                    Property.location.icontains(text, autoescape=True),
                )
            )
    return stmt


def _segment(stmt: Select, segment: str) -> Select:
    if segment not in SEGMENTS:
        raise AppError("CC_BAD_FILTER", f"Unknown list: {segment}.", status_code=422)
    cond = _SEGMENT_COND.get(segment)
    return stmt.where(cond()) if cond else stmt


async def counts(session: AsyncSession, staff: Staff, **filters: Any) -> dict[str, Any]:
    """The five counts, the two state breakdowns and the value on offer, under the filters."""
    staff.require(AREA)
    out = []
    for segment, (key, label, definition) in SEGMENTS.items():
        stmt = _segment(_base(**filters), segment).with_only_columns(func.count(Property.id))
        out.append(
            {
                "key": key,
                "segment": segment,
                "label": label,
                "definition": definition,
                "value": int(await session.scalar(stmt) or 0),
            }
        )
    base = _base(**filters).subquery()
    by_status = dict(
        (await session.execute(select(base.c.status, func.count()).group_by(base.c.status))).all()
    )
    by_build = dict(
        (
            await session.execute(
                select(base.c.construction_status, func.count()).group_by(
                    base.c.construction_status
                )
            )
        ).all()
    )
    offered = (
        await session.execute(
            select(base.c.currency, func.sum(base.c.total_value))
            .where(base.c.status.in_(_PUBLISHED))
            .group_by(base.c.currency)
            .order_by(base.c.currency)
        )
    ).all()
    return {
        "counts": out,
        "by_status": [
            {
                "status": s,
                "label": STATUS_LABEL[s],
                "value": int(by_status.get(PropertyStatus(s), 0)),
            }
            for s in STATUSES
        ],
        "by_construction": [
            {"status": c, "label": CONSTRUCTION_LABEL[c], "value": int(by_build.get(c, 0))}
            for c in CONSTRUCTION
        ],
        # K-11: the value of what is published, per currency (never added across currencies)
        "offered": [
            {"currency": cur, "value": str(decimal.Decimal(v or 0).quantize(_CENT))}
            for cur, v in offered
        ],
        "test_excluded": not filters.get("include_test", False),
    }


async def _rows(session: AsyncSession, props: list[Property]) -> list[dict[str, Any]]:
    await property_service.attach_live_investors(session, props)
    dev_ids = {p.developer_id for p in props if p.developer_id}
    proj_ids = {p.project_id for p in props if p.project_id}
    devs = (
        dict(
            (
                await session.execute(
                    select(SavedDeveloper.id, SavedDeveloper.name).where(
                        among(SavedDeveloper.id, dev_ids)
                    )
                )
            ).all()
        )
        if dev_ids
        else {}
    )
    projs = (
        dict(
            (
                await session.execute(
                    select(Project.id, Project.name).where(among(Project.id, proj_ids))
                )
            ).all()
        )
        if proj_ids
        else {}
    )
    ids = [p.id for p in props]
    spv = (
        set(
            await session.scalars(
                select(Document.property_id)
                .where(among(Document.property_id, ids), Document.type == "spv")
                .distinct()
            )
        )
        if ids
        else set()
    )
    return [
        {
            "id": str(p.id),
            "title": p.title,
            "slug": p.slug,
            "location": p.location,
            "country": p.country,
            "status": str(p.status.value if hasattr(p.status, "value") else p.status),
            "construction": p.construction_status,
            "currency": p.currency,
            "total_value": str(p.total_value),
            "approved_value": str(p.approved_value) if p.approved_value is not None else None,
            "unit_price": str(p.unit_price),
            "total_units": p.total_units,
            "available_units": p.available_units,
            "sold_units": getattr(p, "_sold_units", 0),
            "investors": getattr(p, "_live_investors", 0),
            "developer": None
            if p.developer_id is None
            else {"id": str(p.developer_id), "name": devs.get(p.developer_id)},
            "project": None
            if p.project_id is None
            else {"id": str(p.project_id), "name": projs.get(p.project_id)},
            "spv_document": p.id in spv,
            "test": is_test_listing(p),
            # what the admin entered for the site's card (shown there when larger)
            "entered_investors": p.entered_investors,
            "created_at": p.created_at.isoformat() if p.created_at else None,
        }
        for p in props
    ]


async def properties(
    session: AsyncSession,
    staff: Staff,
    *,
    segment: str = "all",
    limit: int = 50,
    offset: int = 0,
    **filters: Any,
) -> dict[str, Any]:
    staff.require(AREA)
    limit = max(1, min(limit, PAGE_MAX))
    offset = max(0, min(offset, OFFSET_MAX))
    stmt = _segment(_base(**filters), segment)
    total = await session.scalar(stmt.with_only_columns(func.count(Property.id)))
    page = list(
        await session.scalars(
            stmt.order_by(Property.created_at.desc(), Property.id.desc())
            .limit(limit)
            .offset(offset)
        )
    )
    key, label, definition = SEGMENTS[segment]
    return {
        "segment": segment,
        "key": key,
        "label": label,
        "definition": definition,
        "total": int(total or 0),
        "limit": limit,
        "offset": offset,
        "rows": await _rows(session, page),
    }


async def facets(session: AsyncSession, staff: Staff) -> dict[str, Any]:
    """What the filters offer: countries, developers and projects in use (test listings out)."""
    staff.require(AREA)
    live = and_(_listed(), ~_is_test())
    countries = list(
        await session.scalars(
            select(Property.country)
            .where(live, Property.country.is_not(None))
            .distinct()
            .order_by(Property.country)
        )
    )
    devs = (
        await session.execute(
            select(SavedDeveloper.id, SavedDeveloper.name)
            .where(exists().where(Property.developer_id == SavedDeveloper.id, live))
            .order_by(SavedDeveloper.name)
        )
    ).all()
    projs = (
        await session.execute(
            select(Project.id, Project.name)
            .where(exists().where(Property.project_id == Project.id, live))
            .order_by(Project.name)
        )
    ).all()
    return {
        "countries": countries,
        "developers": [{"id": str(i), "name": n} for i, n in devs],
        "projects": [{"id": str(i), "name": n} for i, n in projs],
        "statuses": [{"value": s, "label": STATUS_LABEL[s]} for s in STATUSES],
        "construction": [{"value": c, "label": CONSTRUCTION_LABEL[c]} for c in CONSTRUCTION],
    }


async def export_csv(
    session: AsyncSession,
    staff: Staff,
    *,
    segment: str = "all",
    ip: str | None = None,
    **filters: Any,
) -> tuple[bytes, str]:
    staff.require_export(AREA)
    stmt = _segment(_base(**filters), segment)
    check_size(int(await session.scalar(stmt.with_only_columns(func.count(Property.id))) or 0))
    props = list(await session.scalars(stmt.order_by(Property.created_at.desc(), Property.id)))
    rows = await _rows(session, props)
    key, label, definition = SEGMENTS[segment]
    shown = {
        k: v
        for k, v in filters.items()
        if v not in (None, "") and not (k == "include_test" and v is False)
    }
    filters_text = "; ".join([f"list={segment}"] + [f"{k}={v}" for k, v in shown.items()])
    return await csv_download(
        session,
        staff,
        list_key="properties",
        title=f"{label} ({key}): {definition}",
        entity_type="property",
        filters_text=filters_text,
        header=[
            "Property id",
            "Title",
            "Location",
            "Country",
            "Listing state",
            "Construction state",
            "Currency",
            "Total value",
            "Approved value",
            "Unit price",
            "Units",
            "Units still for sale",
            "Units sold",
            "Investors",
            "Developer",
            "Project",
            "SPV document",
            "Test listing",
        ],
        rows=[
            [
                r["id"],
                r["title"],
                r["location"],
                r["country"] or "",
                STATUS_LABEL.get(r["status"], r["status"]),
                CONSTRUCTION_LABEL.get(r["construction"], r["construction"]),
                r["currency"],
                r["total_value"],
                r["approved_value"] or "",
                r["unit_price"],
                r["total_units"],
                r["available_units"],
                r["sold_units"],
                r["investors"],
                (r["developer"] or {}).get("name") or "",
                (r["project"] or {}).get("name") or "",
                "yes" if r["spv_document"] else "no",
                "yes" if r["test"] else "no",
            ]
            for r in rows
        ],
        ip=ip,
    )


# --------------------------------------------------------------------------- projects (S-20)
async def projects(session: AsyncSession, staff: Staff) -> dict[str, Any]:
    """Every project with its developer and how many of its listings there are (test ones
    out), split by listing state."""
    staff.require(AREA)
    live = and_(_listed(), ~_is_test())
    per = (
        select(
            Property.project_id.label("pid"),
            func.count(Property.id).label("listings"),
            func.count(Property.id).filter(Property.status.in_(_PUBLISHED)).label("published"),
        )
        .where(live, Property.project_id.is_not(None))
        .group_by(Property.project_id)
        .subquery()
    )
    rows = (
        await session.execute(
            select(Project, SavedDeveloper.name, per.c.listings, per.c.published)
            .outerjoin(SavedDeveloper, SavedDeveloper.id == Project.developer_id)
            .outerjoin(per, per.c.pid == Project.id)
            .order_by(Project.name)
        )
    ).all()
    return {
        "total": len(rows),
        "rows": [
            {
                "id": str(p.id),
                "name": p.name,
                "stage": p.stage,
                "currency": p.currency,
                "value": None if p.value is None else str(p.value.quantize(_CENT)),
                "developer": None
                if p.developer_id is None
                else {"id": str(p.developer_id), "name": dev},
                "listings": int(listings or 0),
                "published": int(published or 0),
                "created_at": p.created_at.isoformat() if p.created_at else None,
            }
            for p, dev, listings, published in rows
        ],
    }


async def project(session: AsyncSession, staff: Staff, project_id: str) -> dict[str, Any]:
    """A project's file: its data and its listings, with the same rows as the property list."""
    staff.require(AREA)
    try:
        pid = uuid.UUID(project_id)
    except ValueError as exc:
        raise AppError("CC_NOT_FOUND", "No such project.", status_code=404) from exc
    p = await session.get(Project, pid)
    if p is None:
        raise AppError("CC_NOT_FOUND", "No such project.", status_code=404)
    dev = await session.get(SavedDeveloper, p.developer_id) if p.developer_id else None
    props = list(
        await session.scalars(
            select(Property)
            .where(Property.project_id == p.id, _listed())
            .order_by(Property.created_at.desc(), Property.id.desc())
            .limit(PAGE_MAX)
        )
    )
    rows = await _rows(session, props)
    live = and_(Property.project_id == p.id, _listed(), ~_is_test())
    listings, units = (
        await session.execute(
            select(func.count(Property.id), func.coalesce(func.sum(Property.total_units), 0)).where(
                live
            )
        )
    ).one()
    live_ids = list(await session.scalars(select(Property.id).where(live)))
    probe = [Property(id=i) for i in live_ids]
    await property_service.attach_live_investors(session, probe)
    return {
        "id": str(p.id),
        "name": p.name,
        "stage": p.stage,
        "currency": p.currency,
        "value": None if p.value is None else str(p.value.quantize(_CENT)),
        "developer": None if dev is None else {"id": str(dev.id), "name": dev.name},
        "created_at": p.created_at.isoformat() if p.created_at else None,
        "listings": rows,
        # test listings are shown (marked) but never counted, as in the projects list
        "listings_total": int(listings or 0),
        "units": int(units or 0),
        "units_sold": sum(getattr(x, "_sold_units", 0) for x in probe),
    }
