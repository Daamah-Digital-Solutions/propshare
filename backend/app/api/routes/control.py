"""Control Center API (/api/v1/cc): staff only, two-factor sign-in on, rights per area (DF-18).

GET  /cc/me                 who is signed in, their roles, and what each area allows them
GET  /cc/audit              the audit log, filtered (S-55)
GET  /cc/audit/facets       the actions and record types in it, for the filter lists
GET  /cc/audit/export.csv   the filtered log as CSV; the download is itself logged
GET  /cc/audit/{id}         one entry with its values before and after
GET  /cc/search?q=          one search box over the areas the role opens (S-09)
GET  /cc/staff/roles        the roles, what each opens and how many hold it (S-54)
PATCH /cc/staff/roles/{key} change what a role opens or sees in full
GET  /cc/staff/members      who holds which role
POST /cc/staff/members      give a role to an account (by email)
DELETE /cc/staff/members/{grant_id}   take it back
GET  /cc/investors/counts   K-01 … K-04 under the filters, each with its definition (S-10)
GET  /cc/investors          the list a count opens (?segment=registered|verified|bought|holding)
GET  /cc/investors/facets   countries, sign-up sources and brokers, for the filters
GET  /cc/investors/export.csv   the list as CSV; the download is logged
GET  /cc/investors/{id}     an investor's file: overview (S-11)
GET  /cc/investors/{id}/{tab}   investments | holdings | installments | returns | certificates
                            | exits | wallet | transfers | payouts | support | audit
GET  /cc/investors/{id}/statements/{kind}   wallet | units | installments | withdrawals (S-12)
GET  /cc/properties/counts  K-05 … K-08 and K-11 under the filters (S-18)
GET  /cc/properties         the list a count opens (?segment=all|contracted|published|open|sold_out)
GET  /cc/properties/facets  countries, developers and projects, for the filters
GET  /cc/properties/export.csv  the list as CSV; the download is logged
GET  /cc/properties/{id}    a property's file: data, documents, valuations and dealings (S-19)
GET  /cc/properties/{id}/{tab}  buyers | overdue | transfers | secondary | liquidity | prices
                            | returns
GET  /cc/properties/{id}/{tab}/export.csv  buyers | prices | returns as CSV, logged
GET  /cc/brokers            the brokers (+ /export.csv, R-12)
GET  /cc/brokers/{id}       a broker's file (+ /referrals, /commissions, /statement.csv R-11)
GET  /cc/secondary          the secondary market (+ /offers, /trades, /trades/{id}, R-13 CSV)
GET  /cc/liquidity          the liquidity market (+ /requests, /requests/{id}, R-15 CSV)
GET  /cc/providers          the liquidity providers (+ /{id}, /{id}/statement.csv R-14)
GET  /cc/projects           the projects, their developer and listings (S-20)
GET  /cc/projects/{id}      a project's file and its listings
GET  /cc/developers         the developers, their projects and listings (S-21)
GET  /cc/developers/{id}    a developer's file: projects, listings, units, sales, documents
GET  /cc/owners             the property owners (S-22)
GET  /cc/owners/{id}        an owner's file: what they submitted, published and uploaded
GET  /cc/owner-submissions  owner submissions by state (?show=review|changes|drafts|decided|all)
GET  /cc/stats              every category: its count, its parties, active in the period (S-45)
GET  /cc/stats/{key}        one category by state, country and month (+ /rows: what a count holds)
POST /cc/exports            prepare a long download in the background (P5-1, S-49)
GET  /cc/exports            my prepared downloads (+ /{id}/file); POST /cc/exports/run (cron)
GET  /cc/builder            the report builder: datasets, tests, templates (P5-4, S-47)
POST /cc/builder/preview    a built report on screen (+ /download: as a file in the background)
POST /cc/builder/templates  save the choices as a template (PUT / DELETE /{id}; /{id}/preview,
                            /{id}/download: run it again)
GET  /cc/schedules          my scheduled reports (POST; PUT / DELETE /{id}; PUT
                            /{id}/active); run by POST /cc/exports/run (P5-5, S-48)
GET  /cc/dictionary         the data and indicator dictionary (P5-6, S-50)
GET  /cc/archive            approved reports (P5-9, S-53; POST /cc/exports/{id}/approve,
                             GET /archive/{id}/file, POST /archive/{id}/check)
GET  /cc/history            holdings, balances or arrears at a month end (P5-8, S-52;
                             GET /export.csv R-29)
GET  /cc/quality            data quality checks (P5-7, S-51; GET /export.csv R-24,
                            /corrections, /{key}; POST /{key}/corrections)
GET  /cc/dashboard          the executive dashboard's screens (P6, S-01 … S-08; /{screen}:
                            its cards and breakdowns, compared with the period before)
GET  /cc/kpis/{key}/records the records an indicator is made of (+ /export.csv)
"""

from __future__ import annotations

import datetime as dt
import logging
from typing import Annotated, Any

from fastapi import APIRouter, BackgroundTasks, Depends, Form, Query, Request, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.deps import AdminOrCronDep, DocLang, SessionDep
from app.core.errors import AppError
from app.models import StaffRole
from app.services import mfa_service
from app.services.control import (
    after_sales,
    archive,
    audit_view,
    bank_desk,
    brokers,
    builder,
    certificates,
    dictionary,
    export_jobs,
    funding_pack,
    history,
    investor_activity,
    investor_file,
    investor_statements,
    investors,
    kpis,
    listers,
    markets,
    money,
    payments,
    properties,
    property_file,
    quality,
    reconciliation,
    reports,
    schedules,
    search,
    staff_admin,
    stats,
    support_desk,
    verification,
    wallets,
)
from app.services.control.access import AREAS, StaffDep
from app.services.doc_lang import doc_language

router = APIRouter(prefix="/api/v1/cc", tags=["control-center"])
log = logging.getLogger(__name__)


@router.get("/me")
async def me(staff: StaffDep, session: SessionDep) -> dict:
    found = await session.execute(
        select(StaffRole.key, StaffRole.name).where(StaffRole.key.in_(staff.roles))
    )
    names: dict[str, str] = {key: name for key, name in found.all()}
    return {
        "user_id": str(staff.user_id),
        "email": staff.email,
        "roles": [{"key": r, "name": names.get(r, r)} for r in staff.roles],
        "areas": {
            a: {
                "access": staff.access(a),
                "export": staff.can_export(a),
                "approve": staff.can_approve(a),
                "preview": staff.can_preview(a),
                # the approval ceiling in USD, when there is one
                "limit": None
                if not staff.can_approve(a) or staff.approves.get(a) is None
                else str(staff.approves[a]),
            }
            for a in AREAS
        },
        "sees": sorted(staff.sees),
        # two-factor sign-in on for the account: when off, the center suggests turning it on
        "two_factor": await mfa_service.is_enabled(session, staff.user_id),
    }


def _audit_filters(
    actor: str | None = None,
    action: str | None = None,
    entity_type: str | None = None,
    entity_id: str | None = None,
    date_from: Annotated[str | None, Query(alias="from")] = None,
    date_to: Annotated[str | None, Query(alias="to")] = None,
    money: bool = False,
) -> dict:
    return {
        "actor": actor,
        "action": action,
        "entity_type": entity_type,
        "entity_id": entity_id,
        "date_from": date_from,
        "date_to": date_to,
        "money": money,
    }


AuditFilters = Annotated[dict, Depends(_audit_filters)]


@router.get("/audit")
async def audit_list(
    staff: StaffDep,
    session: SessionDep,
    filters: AuditFilters,
    limit: Annotated[int, Query(ge=1, le=audit_view.PAGE_MAX)] = 50,
    offset: Annotated[int, Query(ge=0, le=audit_view.OFFSET_MAX)] = 0,
) -> dict:
    return await audit_view.entries(session, staff, limit=limit, offset=offset, **filters)


@router.get("/audit/facets")
async def audit_facets(staff: StaffDep, session: SessionDep) -> dict:
    return await audit_view.facets(session, staff)


@router.get("/audit/export.csv")
async def audit_export(
    staff: StaffDep, session: SessionDep, request: Request, filters: AuditFilters
) -> Response:
    data, name = await audit_view.export_csv(
        session, staff, ip=request.client.host if request.client else None, **filters
    )
    return _csv(data, name)


def _csv(data: bytes, name: str) -> Response:
    return Response(
        content=data,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/audit/{entry_id}")
async def audit_entry(entry_id: str, staff: StaffDep, session: SessionDep) -> dict:
    return await audit_view.entry(session, staff, entry_id)


@router.get("/search")
async def find(
    staff: StaffDep,
    session: SessionDep,
    q: Annotated[str, Query(max_length=200)] = "",
) -> dict:
    return await search.search(session, staff, q)


def _ip(request: Request) -> str | None:
    return request.client.host if request.client else None


class AreaRight(BaseModel):
    access: str
    export: bool = False
    approve: bool | None = None  # not sent: kept as it is
    preview: bool | None = None


class RoleRightsIn(BaseModel):
    areas: dict[str, AreaRight] | None = None
    sees: list[str] | None = None
    # area -> the largest total (USD) the role approves; "" or null: no ceiling
    limits: dict[str, str | None] | None = None


class GrantIn(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    role_key: str = Field(min_length=1, max_length=64)


@router.get("/staff/roles")
async def staff_roles(staff: StaffDep, session: SessionDep) -> list[dict]:
    return await staff_admin.roles(session, staff)


@router.patch("/staff/roles/{key}")
async def staff_role_update(
    key: str, body: RoleRightsIn, staff: StaffDep, session: SessionDep, request: Request
) -> dict:
    areas = (
        {a: r.model_dump(exclude_none=True) for a, r in body.areas.items()}
        if body.areas is not None
        else None
    )
    return await staff_admin.update_role(
        session, staff, key, areas=areas, sees=body.sees, limits=body.limits, ip=_ip(request)
    )


@router.get("/staff/members")
async def staff_members(staff: StaffDep, session: SessionDep) -> list[dict]:
    return await staff_admin.members(session, staff)


@router.post("/staff/members", status_code=201)
async def staff_grant(
    body: GrantIn, staff: StaffDep, session: SessionDep, request: Request
) -> dict:
    return await staff_admin.grant(
        session, staff, email=body.email, role_key=body.role_key, ip=_ip(request)
    )


@router.delete("/staff/members/{grant_id}", status_code=204)
async def staff_revoke(
    grant_id: str, staff: StaffDep, session: SessionDep, request: Request
) -> Response:
    await staff_admin.revoke(session, staff, grant_id=grant_id, ip=_ip(request))
    return Response(status_code=204)


def _investor_filters(
    country: Annotated[str | None, Query(max_length=8)] = None,
    kyc: Annotated[str | None, Query(max_length=16)] = None,
    source: Annotated[str | None, Query(max_length=32)] = None,
    broker: Annotated[str | None, Query(max_length=64)] = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    include_test: bool = False,
    include_closed: bool = False,
) -> dict:
    return {
        "country": country,
        "kyc": kyc,
        "source": source,
        "broker": broker,
        "q": q,
        "include_test": include_test,
        "include_closed": include_closed,
    }


InvestorFilters = Annotated[dict, Depends(_investor_filters)]


@router.get("/investors/counts")
async def investor_counts(staff: StaffDep, session: SessionDep, filters: InvestorFilters) -> dict:
    return await investors.counts(session, staff, **filters)


@router.get("/investors/facets")
async def investor_facets(staff: StaffDep, session: SessionDep) -> dict:
    return await investors.facets(session, staff)


@router.get("/investors/export.csv")
async def investor_export(
    staff: StaffDep,
    session: SessionDep,
    request: Request,
    filters: InvestorFilters,
    segment: str = "registered",
) -> Response:
    data, name = await investors.export_csv(
        session, staff, segment=segment, ip=_ip(request), **filters
    )
    return _csv(data, name)


@router.get("/investors")
async def investor_list(
    staff: StaffDep,
    session: SessionDep,
    filters: InvestorFilters,
    segment: str = "registered",
    limit: Annotated[int, Query(ge=1, le=investors.PAGE_MAX)] = 50,
    offset: Annotated[int, Query(ge=0, le=investors.OFFSET_MAX)] = 0,
) -> dict:
    return await investors.investors(
        session, staff, segment=segment, limit=limit, offset=offset, **filters
    )


# declared after /investors/counts, /facets and /export.csv, which it would otherwise take
@router.get("/investors/{investor_id}")
async def investor_overview(investor_id: str, staff: StaffDep, session: SessionDep) -> dict:
    return await investor_file.overview(session, staff, investor_id)


_TABS = {
    "investments": investor_file.investments,
    "holdings": investor_file.holdings,
    "installments": investor_file.installments,
    "returns": investor_file.returns,
    "certificates": investor_activity.certificates,
    "exits": investor_activity.exits,
    "wallet": investor_activity.wallet,
    "transfers": investor_activity.transfers,
    "payouts": investor_activity.payouts,
    "support": investor_activity.support,
    "audit": investor_activity.audit,
}


@router.get("/investors/{investor_id}/withdrawals.csv")
async def investor_withdrawals_csv(
    investor_id: str,
    staff: StaffDep,
    session: SessionDep,
    request: Request,
    start: dt.date | None = None,
    end: dt.date | None = None,
) -> Response:
    """R-05: the investor's withdrawals statement as a list, so the report library can also
    prepare it as Excel or PDF."""
    body, name, _media = await investor_statements.statement(
        session, staff, investor_id, "withdrawals", fmt="csv", start=start, end=end, ip=_ip(request)
    )
    return _csv(body, name)


@router.get("/investors/{investor_id}/statements/{kind}")
async def investor_statement(
    investor_id: str,
    kind: str,
    staff: StaffDep,
    session: SessionDep,
    request: Request,
    format: str = "pdf",  # noqa: A002
    start: dt.date | None = None,
    end: dt.date | None = None,
    plan_id: str | None = None,
    lang: DocLang = None,
) -> Response:
    """S-12: one of the investor's statements, as they would download it; logged."""
    with doc_language(lang):
        body, name, media = await investor_statements.statement(
            session,
            staff,
            investor_id,
            kind,
            fmt=format,
            start=start,
            end=end,
            plan_id=plan_id,
            ip=_ip(request),
        )
    return Response(
        content=body,
        media_type=media,
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/investors/{investor_id}/{tab}")
async def investor_tab(
    investor_id: str,
    tab: str,
    staff: StaffDep,
    session: SessionDep,
    withdrawal: Annotated[str | None, Query(max_length=64)] = None,
) -> dict:
    fn = _TABS.get(tab)
    if fn is None:
        staff.require(investor_file.AREA)
        raise AppError("CC_NOT_FOUND", "No such tab in the investor file.", status_code=404)
    if tab == "payouts":
        return await investor_activity.payouts(session, staff, investor_id, withdrawal)
    return await fn(session, staff, investor_id)


def _property_filters(
    status: Annotated[str | None, Query(max_length=16)] = None,
    construction: Annotated[str | None, Query(max_length=32)] = None,
    country: Annotated[str | None, Query(max_length=8)] = None,
    developer: Annotated[str | None, Query(max_length=64)] = None,
    project: Annotated[str | None, Query(max_length=64)] = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    include_test: bool = False,
) -> dict:
    return {
        "status": status,
        "construction": construction,
        "country": country,
        "developer": developer,
        "project": project,
        "q": q,
        "include_test": include_test,
    }


PropertyFilters = Annotated[dict, Depends(_property_filters)]


@router.get("/properties/counts")
async def property_counts(staff: StaffDep, session: SessionDep, filters: PropertyFilters) -> dict:
    return await properties.counts(session, staff, **filters)


@router.get("/properties/facets")
async def property_facets(staff: StaffDep, session: SessionDep) -> dict:
    return await properties.facets(session, staff)


@router.get("/properties/export.csv")
async def property_export(
    staff: StaffDep,
    session: SessionDep,
    request: Request,
    filters: PropertyFilters,
    segment: str = "all",
) -> Response:
    data, name = await properties.export_csv(
        session, staff, segment=segment, ip=_ip(request), **filters
    )
    return _csv(data, name)


@router.get("/properties")
async def property_list(
    staff: StaffDep,
    session: SessionDep,
    filters: PropertyFilters,
    segment: str = "all",
    limit: Annotated[int, Query(ge=1, le=properties.PAGE_MAX)] = 50,
    offset: Annotated[int, Query(ge=0, le=properties.OFFSET_MAX)] = 0,
) -> dict:
    return await properties.properties(
        session, staff, segment=segment, limit=limit, offset=offset, **filters
    )


@router.get("/projects")
async def project_list(staff: StaffDep, session: SessionDep) -> dict:
    return await properties.projects(session, staff)


@router.get("/projects/{project_id}")
async def project_file(project_id: str, staff: StaffDep, session: SessionDep) -> dict:
    return await properties.project(session, staff, project_id)


# declared after /properties/counts, /facets and /export.csv, which it would otherwise take
@router.get("/properties/{property_id}")
async def property_overview(property_id: str, staff: StaffDep, session: SessionDep) -> dict:
    return await property_file.overview(session, staff, property_id)


@router.get("/properties/{property_id}/{tab}/export.csv")
async def property_tab_export(
    property_id: str,
    tab: str,
    staff: StaffDep,
    session: SessionDep,
    request: Request,
    include_test: bool = False,
) -> Response:
    data, name = await property_file.export_csv(
        session, staff, property_id, tab, include_test=include_test, ip=_ip(request)
    )
    return _csv(data, name)


@router.get("/properties/{property_id}/{tab}")
async def property_tab(
    property_id: str, tab: str, staff: StaffDep, session: SessionDep, include_test: bool = False
) -> dict:
    fn = property_file.TABS.get(tab)
    if fn is None:
        staff.require(property_file.AREA)
        raise AppError("CC_NOT_FOUND", "No such tab in the property file.", status_code=404)
    if tab == "buyers":
        return await property_file.buyers(session, staff, property_id, include_test=include_test)
    return await fn(session, staff, property_id)


@router.get("/listers/sales/export.csv")
async def lister_sales_export(
    staff: StaffDep,
    session: SessionDep,
    request: Request,
    developer: Annotated[str | None, Query(max_length=64)] = None,
    owner: Annotated[str | None, Query(max_length=64)] = None,
    start: dt.date | None = None,
    end: dt.date | None = None,
) -> Response:
    """R-10: developer and owner sales, one line per listing."""
    data, name = await listers.sales_csv(
        session,
        staff,
        developer_id=developer,
        owner_id=owner,
        start=start,
        end=end,
        ip=_ip(request),
    )
    return _csv(data, name)


@router.get("/developers")
async def developer_list(staff: StaffDep, session: SessionDep) -> dict:
    return await listers.developers(session, staff)


@router.get("/developers/{developer_id}")
async def developer_file(developer_id: str, staff: StaffDep, session: SessionDep) -> dict:
    return await listers.developer(session, staff, developer_id)


@router.get("/owners")
async def owner_list(staff: StaffDep, session: SessionDep, include_test: bool = False) -> dict:
    return await listers.owners(session, staff, include_test=include_test)


@router.get("/owners/{owner_id}")
async def owner_file(owner_id: str, staff: StaffDep, session: SessionDep) -> dict:
    return await listers.owner(session, staff, owner_id)


@router.get("/owner-submissions")
async def owner_submissions(
    staff: StaffDep, session: SessionDep, show: Annotated[str, Query(max_length=16)] = "review"
) -> dict:
    return await listers.submissions(session, staff, show)


class DecisionIn(BaseModel):
    action: str = Field(max_length=32)
    note: str | None = Field(default=None, max_length=2000)


@router.get("/owner-submissions/{prop_id}")
async def owner_submission(prop_id: str, staff: StaffDep, session: SessionDep) -> dict:
    return await listers.submission(session, staff, prop_id)


@router.post("/owner-submissions/{prop_id}/decision")
async def owner_submission_decide(
    prop_id: str, body: DecisionIn, staff: StaffDep, session: SessionDep
) -> dict:
    return await listers.decide(session, staff, prop_id, body.action, body.note)


# --------------------------------------------------------------------------- brokers (S-24..26)
Day = Annotated[dt.date | None, Query()]


@router.get("/brokers/export.csv")
async def brokers_export(
    staff: StaffDep,
    session: SessionDep,
    request: Request,
    include_test: bool = False,
    start: Annotated[dt.date | None, Query()] = None,
    end: Annotated[dt.date | None, Query()] = None,
) -> Response:
    sc = brokers.scope(include_test, start, end)
    data, name = await brokers.all_csv(session, staff, sc=sc, ip=_ip(request))
    return _csv(data, name)


@router.get("/brokers")
async def broker_list(
    staff: StaffDep,
    session: SessionDep,
    include_test: bool = False,
    start: Annotated[dt.date | None, Query()] = None,
    end: Annotated[dt.date | None, Query()] = None,
) -> dict:
    return await brokers.brokers(session, staff, brokers.scope(include_test, start, end))


@router.get("/brokers/{broker_id}")
async def broker_file(
    broker_id: str, staff: StaffDep, session: SessionDep, start: Day = None, end: Day = None,
    include_test: bool = False,
) -> dict:  # fmt: skip
    sc = brokers.scope(include_test, start, end)
    return await brokers.broker(session, staff, broker_id, sc)


@router.get("/brokers/{broker_id}/referrals")
async def broker_referrals(
    broker_id: str, staff: StaffDep, session: SessionDep, start: Day = None, end: Day = None,
    include_test: bool = False,
) -> dict:  # fmt: skip
    sc = brokers.scope(include_test, start, end)
    return await brokers.referrals(session, staff, broker_id, sc)


@router.get("/brokers/{broker_id}/commissions")
async def broker_commissions(
    broker_id: str,
    staff: StaffDep,
    session: SessionDep,
    state: Annotated[str | None, Query(max_length=16)] = None,
    start: Day = None,
    end: Day = None,
    include_test: bool = False,
) -> dict:
    return await brokers.commissions(
        session, staff, broker_id, state=state, sc=brokers.scope(include_test, start, end)
    )


@router.get("/brokers/{broker_id}/statement.csv")
async def broker_statement(
    broker_id: str,
    staff: StaffDep,
    session: SessionDep,
    request: Request,
    start: Annotated[dt.date | None, Query()] = None,
    end: Annotated[dt.date | None, Query()] = None,
    state: Annotated[str | None, Query(max_length=16)] = None,
    include_test: bool = False,
) -> Response:
    data, name = await brokers.statement_csv(
        session, staff, broker_id, sc=brokers.scope(include_test, start, end), state=state,
        ip=_ip(request),
    )  # fmt: skip
    return _csv(data, name)


# --------------------------------------------------------------------------- markets (S-27..31)
PropQ = Annotated[str | None, Query(max_length=64)]
StateQ = Annotated[str, Query(max_length=16)]


TestQ = Annotated[bool, Query()]


@router.get("/secondary")
async def secondary_summary(
    staff: StaffDep, session: SessionDep, start: Day = None, end: Day = None,
    property: PropQ = None, include_test: TestQ = False,
) -> dict:  # fmt: skip
    return await markets.secondary(
        session, staff, start=start, end=end, property_id=property, include_test=include_test
    )


@router.get("/secondary/offers")
async def secondary_offers(
    staff: StaffDep, session: SessionDep, state: StateQ = "active", property: PropQ = None,
    include_test: TestQ = False,
) -> dict:  # fmt: skip
    return await markets.offers(
        session, staff, state=state, property_id=property, include_test=include_test
    )


@router.get("/secondary/trades/export.csv")
async def secondary_trades_export(
    staff: StaffDep,
    session: SessionDep,
    request: Request,
    start: Day = None,
    end: Day = None,
    property: PropQ = None,
    include_test: TestQ = False,
) -> Response:
    data, name = await markets.trades_csv(
        session, staff, start=start, end=end, property_id=property, include_test=include_test,
        ip=_ip(request),
    )  # fmt: skip
    return _csv(data, name)


@router.get("/secondary/trades")
async def secondary_trades(
    staff: StaffDep, session: SessionDep, start: Day = None, end: Day = None,
    property: PropQ = None, include_test: TestQ = False,
) -> dict:  # fmt: skip
    return await markets.trades(
        session, staff, start=start, end=end, property_id=property, include_test=include_test
    )


@router.get("/secondary/trades/{trade_id}")
async def secondary_trade(trade_id: str, staff: StaffDep, session: SessionDep) -> dict:
    return await markets.trade(session, staff, trade_id)


@router.get("/liquidity")
async def liquidity_summary(
    staff: StaffDep, session: SessionDep, start: Day = None, end: Day = None,
    include_test: TestQ = False,
) -> dict:  # fmt: skip
    return await markets.liquidity(session, staff, start=start, end=end, include_test=include_test)


@router.get("/liquidity/requests/export.csv")
async def liquidity_requests_export(
    staff: StaffDep, session: SessionDep, request: Request, state: StateQ = "all",
    include_test: TestQ = False,
) -> Response:  # fmt: skip
    data, name = await markets.requests_csv(
        session, staff, state=state, include_test=include_test, ip=_ip(request)
    )
    return _csv(data, name)


@router.get("/liquidity/requests")
async def liquidity_requests(
    staff: StaffDep, session: SessionDep, state: StateQ = "open", include_test: TestQ = False
) -> dict:
    return await markets.requests(session, staff, state=state, include_test=include_test)


@router.get("/liquidity/requests/{request_id}")
async def liquidity_request(request_id: str, staff: StaffDep, session: SessionDep) -> dict:
    return await markets.request(session, staff, request_id)


@router.get("/providers")
async def provider_list(staff: StaffDep, session: SessionDep, include_test: TestQ = False) -> dict:
    return await markets.providers(session, staff, include_test=include_test)


@router.get("/providers/{provider_id}")
async def provider_file(provider_id: str, staff: StaffDep, session: SessionDep) -> dict:
    return await markets.provider(session, staff, provider_id)


@router.get("/providers/{provider_id}/statement.csv")
async def provider_statement(
    provider_id: str, staff: StaffDep, session: SessionDep, request: Request
) -> Response:
    data, name = await markets.provider_csv(session, staff, provider_id, ip=_ip(request))
    return _csv(data, name)


# --------------------------------------------------------------------------- certificates (S-41)
PayQ = Annotated[str | None, Query(max_length=16)]


@router.get("/certificates/export.csv")
async def certificates_export(
    staff: StaffDep,
    session: SessionDep,
    request: Request,
    state: StateQ = "all",
    payment: PayQ = None,
    property: PropQ = None,
    include_test: bool = False,
) -> Response:
    data, name = await certificates.register_csv(
        session, staff, state=state, payment=payment, property_id=property,
        include_test=include_test, ip=_ip(request),
    )  # fmt: skip
    return _csv(data, name)


@router.get("/certificates/watchlist")
async def certificates_watchlist(
    staff: StaffDep,
    session: SessionDep,
    kind: StateQ = "missing",
    property: PropQ = None,
    include_test: bool = False,
) -> dict:
    return await certificates.watchlist(
        session, staff, kind=kind, property_id=property, include_test=include_test
    )


@router.get("/certificates")
async def certificate_register(
    staff: StaffDep,
    session: SessionDep,
    state: StateQ = "valid",
    payment: PayQ = None,
    property: PropQ = None,
    include_test: bool = False,
) -> dict:
    return await certificates.register(
        session, staff, state=state, payment=payment, property_id=property,
        include_test=include_test,
    )  # fmt: skip


# --------------------------------------------------------------------------- after-sales (S-42)
def _after(
    kind: str, state: str | None, start: dt.date | None, end: dt.date | None,
    party: str | None, property: str | None, include_test: bool,
) -> after_sales.Filters:  # fmt: skip
    return after_sales.Filters(
        kind=kind, state=state or None, start=start, end=end, party_id=party,
        property_id=property, include_test=include_test,
    )  # fmt: skip


@router.get("/after-sales/export.csv")
async def after_sales_export(
    staff: StaffDep,
    session: SessionDep,
    request: Request,
    kind: StateQ = "installments",
    state: Annotated[str | None, Query(max_length=16)] = None,
    start: dt.date | None = None,
    end: dt.date | None = None,
    party: PropQ = None,
    property: PropQ = None,
    include_test: bool = False,
) -> Response:
    f = _after(kind, state, start, end, party, property, include_test)
    data, name = await after_sales.operations_csv(session, staff, f, ip=_ip(request))
    return _csv(data, name)


@router.get("/after-sales/summary")
async def after_sales_summary(
    staff: StaffDep,
    session: SessionDep,
    start: dt.date | None = None,
    end: dt.date | None = None,
    party: PropQ = None,
    property: PropQ = None,
    include_test: bool = False,
) -> dict:
    f = _after("installments", None, start, end, party, property, include_test)
    return await after_sales.summary(session, staff, f)


@router.get("/after-sales")
async def after_sales_list(
    staff: StaffDep,
    session: SessionDep,
    kind: StateQ = "installments",
    state: Annotated[str | None, Query(max_length=16)] = None,
    start: dt.date | None = None,
    end: dt.date | None = None,
    party: PropQ = None,
    property: PropQ = None,
    include_test: bool = False,
) -> dict:
    f = _after(kind, state, start, end, party, property, include_test)
    return await after_sales.operations(session, staff, f)


# --------------------------------------------------------------- requests and exceptions (S-43/44)
ShortQ = Annotated[str | None, Query(max_length=40)]


def _desk(
    state: str | None, start: dt.date | None, end: dt.date | None, assignee: str | None,
    type_: str | None = None, include_test: bool = False,
) -> support_desk.Filters:  # fmt: skip
    return support_desk.Filters(
        state=state or None, start=start, end=end, assignee=assignee or None,
        type=type_ or None, include_test=include_test,
    )  # fmt: skip


@router.get("/support/requests/export.csv")
async def support_requests_export(
    staff: StaffDep,
    session: SessionDep,
    request: Request,
    state: ShortQ = None,
    start: dt.date | None = None,
    end: dt.date | None = None,
    assignee: ShortQ = None,
    include_test: bool = False,
) -> Response:
    f = _desk(state, start, end, assignee, include_test=include_test)
    data, name = await support_desk.requests_csv(session, staff, f, ip=_ip(request))
    return _csv(data, name)


@router.get("/support/requests")
async def support_requests(
    staff: StaffDep,
    session: SessionDep,
    state: ShortQ = None,
    start: dt.date | None = None,
    end: dt.date | None = None,
    assignee: ShortQ = None,
    include_test: bool = False,
) -> dict:
    f = _desk(state, start, end, assignee, include_test=include_test)
    return await support_desk.requests(session, staff, f)


@router.get("/support/exceptions/export.csv")
async def support_exceptions_export(
    staff: StaffDep,
    session: SessionDep,
    request: Request,
    state: ShortQ = None,
    type: ShortQ = None,
    start: dt.date | None = None,
    end: dt.date | None = None,
    assignee: ShortQ = None,
) -> Response:
    f = _desk(state, start, end, assignee, type)
    data, name = await support_desk.exceptions_csv(session, staff, f, ip=_ip(request))
    return _csv(data, name)


@router.get("/support/exceptions")
async def support_exceptions(
    staff: StaffDep,
    session: SessionDep,
    state: ShortQ = None,
    type: ShortQ = None,
    start: dt.date | None = None,
    end: dt.date | None = None,
    assignee: ShortQ = None,
) -> dict:
    f = _desk(state, start, end, assignee, type)
    return await support_desk.exceptions(session, staff, f)


class CaseAssignIn(BaseModel):
    assignee_id: str | None = Field(default=None, max_length=64)


class CaseHandleIn(BaseModel):
    action_taken: str | None = Field(default=None, max_length=2000)
    outcome: str | None = Field(default=None, max_length=32)
    close: bool = False


@router.post("/support/exceptions/{case_id}/assign")
async def support_exception_assign(
    case_id: str, body: CaseAssignIn, staff: StaffDep, session: SessionDep
) -> dict:
    return await support_desk.assign(session, staff, case_id, body.assignee_id)


@router.post("/support/exceptions/{case_id}/handle")
async def support_exception_handle(
    case_id: str, body: CaseHandleIn, staff: StaffDep, session: SessionDep
) -> dict:
    return await support_desk.handle(
        session,
        staff,
        case_id,
        action_taken=body.action_taken,
        outcome=body.outcome,
        close=body.close,
    )


class TicketReplyIn(BaseModel):
    body: str = Field(max_length=4000)  # the most a ticket message keeps (ticket_service)
    internal: bool = False
    status: str | None = Field(default=None, max_length=32)
    action_taken: str | None = Field(default=None, max_length=2000)
    outcome: str | None = Field(default=None, max_length=32)


class TicketStatusIn(BaseModel):
    status: str = Field(max_length=32)


@router.get("/support/tickets/{ticket_id}")
async def support_ticket(ticket_id: str, staff: StaffDep, session: SessionDep) -> dict:
    return await support_desk.ticket_file(session, staff, ticket_id)


@router.post("/support/tickets/{ticket_id}/reply")
async def support_ticket_reply(
    ticket_id: str, body: TicketReplyIn, staff: StaffDep, session: SessionDep
) -> dict:
    return await support_desk.ticket_reply(
        session,
        staff,
        ticket_id,
        body=body.body,
        internal=body.internal,
        status=body.status,
        action_taken=body.action_taken,
        outcome=body.outcome,
    )


@router.post("/support/tickets/{ticket_id}/status")
async def support_ticket_status(
    ticket_id: str, body: TicketStatusIn, staff: StaffDep, session: SessionDep
) -> dict:
    return await support_desk.ticket_status(session, staff, ticket_id, body.status)


@router.post("/support/tickets/{ticket_id}/take")
async def support_ticket_take(ticket_id: str, staff: StaffDep, session: SessionDep) -> dict:
    return await support_desk.ticket_take(session, staff, ticket_id, take=True)


@router.post("/support/tickets/{ticket_id}/release")
async def support_ticket_release(ticket_id: str, staff: StaffDep, session: SessionDep) -> dict:
    return await support_desk.ticket_take(session, staff, ticket_id, take=False)


# --------------------------------------------------------------- verification register (S-13/15/17)
def _verif(
    role: str | None, state: str | None, attention: str | None, include_test: bool
) -> verification.Filters:
    return verification.Filters(
        role=role or None, state=state or None, attention=attention or None,
        include_test=include_test,
    )  # fmt: skip


@router.get("/verification/export.csv")
async def verification_export(
    staff: StaffDep,
    session: SessionDep,
    request: Request,
    role: ShortQ = None,
    state: ShortQ = None,
    attention: ShortQ = None,
    include_test: bool = False,
) -> Response:
    f = _verif(role, state, attention, include_test)
    data, name = await verification.register_csv(session, staff, f, ip=_ip(request))
    return _csv(data, name)


@router.get("/verification")
async def verification_register(
    staff: StaffDep,
    session: SessionDep,
    role: ShortQ = None,
    state: ShortQ = None,
    attention: ShortQ = None,
    include_test: bool = False,
) -> dict:
    return await verification.register(session, staff, _verif(role, state, attention, include_test))


@router.post("/verification/{user_id}/sumsub")
async def verification_open_sumsub(
    user_id: str, staff: StaffDep, session: SessionDep, request: Request
) -> dict:
    return await verification.open_in_sumsub(session, staff, user_id, ip=_ip(request))


# ------------------------------------------------------- payments and gateway messages (S-33/34)
def _pay(
    state: str | None, purpose: str | None, method: str | None, start: dt.date | None,
    end: dt.date | None, party: str | None, include_test: bool,
) -> payments.Filters:  # fmt: skip
    return payments.Filters(
        state=state or None, purpose=purpose or None, method=method or None, start=start,
        end=end, party_id=party, include_test=include_test,
    )  # fmt: skip


@router.get("/payments/export.csv")
async def payments_export(
    staff: StaffDep,
    session: SessionDep,
    request: Request,
    state: ShortQ = None,
    purpose: ShortQ = None,
    method: ShortQ = None,
    start: dt.date | None = None,
    end: dt.date | None = None,
    party: PropQ = None,
    include_test: bool = False,
) -> Response:
    f = _pay(state, purpose, method, start, end, party, include_test)
    data, name = await payments.payments_csv(session, staff, f, ip=_ip(request))
    return _csv(data, name)


@router.get("/payments/messages/{message_id}")
async def payment_message(
    message_id: str, staff: StaffDep, session: SessionDep, request: Request
) -> dict:
    return await payments.message_body(session, staff, message_id, ip=_ip(request))


@router.get("/payments/messages")
async def payment_messages(
    staff: StaffDep,
    session: SessionDep,
    provider: ShortQ = None,
    channel: ShortQ = None,
    kind: ShortQ = None,
    start: dt.date | None = None,
    end: dt.date | None = None,
) -> dict:
    return await payments.messages(
        session, staff, provider=provider or None, channel=channel or None, kind=kind or None,
        start=start, end=end,
    )  # fmt: skip


@router.get("/payments")
async def payments_register(
    staff: StaffDep,
    session: SessionDep,
    state: ShortQ = None,
    purpose: ShortQ = None,
    method: ShortQ = None,
    start: dt.date | None = None,
    end: dt.date | None = None,
    party: PropQ = None,
    include_test: bool = False,
) -> dict:
    f = _pay(state, purpose, method, start, end, party, include_test)
    return await payments.payments(session, staff, f)


# ------------------------------------------------------------------ wallets (S-39 / S-40)
@router.get("/wallets/export.csv")
async def wallets_export(
    staff: StaffDep,
    session: SessionDep,
    request: Request,
    has: ShortQ = None,
    include_test: bool = False,
) -> Response:
    f = wallets.Filters(has=has or None, include_test=include_test)
    data, name = await wallets.wallets_csv(session, staff, f, ip=_ip(request))
    return _csv(data, name)


@router.get("/wallets/{user_id}")
async def wallet_statement(
    user_id: str,
    staff: StaffDep,
    session: SessionDep,
    start: dt.date | None = None,
    end: dt.date | None = None,
) -> dict:
    return await wallets.statement(session, staff, user_id, start=start, end=end)


@router.get("/wallets")
async def wallets_list(
    staff: StaffDep, session: SessionDep, has: ShortQ = None, include_test: bool = False
) -> dict:
    return await wallets.wallets(
        session, staff, wallets.Filters(has=has or None, include_test=include_test)
    )


# ------------------------------------------------- bank accounts and withdrawals (S-32 / S-37)
@router.get("/bank/accounts")
async def bank_accounts(staff: StaffDep, session: SessionDep, include_test: bool = False) -> dict:
    return await bank_desk.accounts(session, staff, include_test=include_test)


def _wd(
    state: str | None, method: str | None, start: dt.date | None, end: dt.date | None,
    party: str | None, include_test: bool,
) -> bank_desk.Filters:  # fmt: skip
    return bank_desk.Filters(
        state=state or None, method=method or None, start=start, end=end, party_id=party,
        include_test=include_test,
    )  # fmt: skip


@router.get("/bank/withdrawals/export.csv")
async def withdrawals_export(
    staff: StaffDep,
    session: SessionDep,
    request: Request,
    state: ShortQ = None,
    method: ShortQ = None,
    start: dt.date | None = None,
    end: dt.date | None = None,
    party: PropQ = None,
    include_test: bool = False,
) -> Response:
    f = _wd(state, method, start, end, party, include_test)
    data, name = await bank_desk.withdrawals_csv(session, staff, f, ip=_ip(request))
    return _csv(data, name)


@router.get("/bank/withdrawals")
async def withdrawals_list(
    staff: StaffDep,
    session: SessionDep,
    state: ShortQ = None,
    method: ShortQ = None,
    start: dt.date | None = None,
    end: dt.date | None = None,
    party: PropQ = None,
    include_test: bool = False,
) -> dict:
    f = _wd(state, method, start, end, party, include_test)
    return await bank_desk.withdrawals(session, staff, f)


class WithdrawalStepIn(BaseModel):
    reference: str | None = Field(default=None, max_length=200)
    reason: str | None = Field(default=None, max_length=500)


@router.get("/bank/withdrawals/{withdrawal_id}")
async def withdrawal_file(withdrawal_id: str, staff: StaffDep, session: SessionDep) -> dict:
    return await bank_desk.withdrawal_file(session, staff, withdrawal_id)


@router.post("/bank/withdrawals/{withdrawal_id}/{step}")
async def withdrawal_step(
    withdrawal_id: str, step: str, body: WithdrawalStepIn, staff: StaffDep, session: SessionDep
) -> dict:
    return await bank_desk.withdrawal_step(
        session, staff, withdrawal_id, step, reference=body.reference, reason=body.reason
    )


# ---------------------------------------- client money, dues and the platform's revenue (S-38)
@router.get("/money")
async def money_overview(
    staff: StaffDep,
    session: SessionDep,
    start: dt.date | None = None,
    end: dt.date | None = None,
    include_test: bool = False,
) -> dict:
    return await money.overview(session, staff, start=start, end=end, include_test=include_test)


@router.get("/money/revenue/export.csv")
async def revenue_export(
    staff: StaffDep,
    session: SessionDep,
    request: Request,
    start: dt.date | None = None,
    end: dt.date | None = None,
    kind: Annotated[str | None, Query(max_length=40)] = None,
    property: Annotated[str | None, Query(max_length=64)] = None,  # noqa: A002
    include_test: bool = False,
) -> Response:
    """R-18: the revenue lines of the period."""
    data, name = await money.revenue_csv(
        session,
        staff,
        start=start,
        end=end,
        kind=kind,
        property_id=property,
        include_test=include_test,
        ip=_ip(request),
    )
    return _csv(data, name)


@router.get("/money/balances/export.csv")
async def balances_export(
    staff: StaffDep, session: SessionDep, request: Request, include_test: bool = False
) -> Response:
    """R-19: client money and the parties' dues now."""
    data, name = await money.balances_csv(
        session, staff, include_test=include_test, ip=_ip(request)
    )
    return _csv(data, name)


# ------------------------------------------------- bank reconciliation and differences (S-35/36)
def _rl(
    account: str | None, statement: str | None, state: str | None, direction: str | None,
    start: dt.date | None, end: dt.date | None,
) -> reconciliation.Filters:  # fmt: skip
    return reconciliation.Filters(
        account=account,
        statement=statement,
        state=state,
        direction=direction,
        start=start,
        end=end,
    )


class LineActionIn(BaseModel):
    target_type: str | None = Field(default=None, max_length=20)
    target_id: str | None = Field(default=None, max_length=64)
    other_line_id: str | None = Field(default=None, max_length=64)
    text: str | None = Field(default=None, max_length=1000)


@router.get("/reconciliation/statements")
async def reconciliation_statements(
    staff: StaffDep, session: SessionDep, account: PropQ = None
) -> dict:
    return await reconciliation.statements(session, staff, account=account)


@router.post("/reconciliation/statements", status_code=201)
async def reconciliation_import(
    staff: StaffDep,
    session: SessionDep,
    account: Annotated[str, Form(max_length=64)],
    file: UploadFile,
    date_order: Annotated[str | None, Form(max_length=8)] = None,
) -> dict:
    data = await file.read(reconciliation.engine.MAX_FILE_BYTES + 1)
    return await reconciliation.import_statement(
        session,
        staff,
        account=account,
        file_name=file.filename or "statement",
        data=data,
        date_order=date_order or None,
    )


@router.post("/reconciliation/accounts/{account_id}/auto-match")
async def reconciliation_auto_match(account_id: str, staff: StaffDep, session: SessionDep) -> dict:
    return await reconciliation.auto_match(session, staff, account_id)


@router.get("/reconciliation/lines")
async def reconciliation_lines(
    staff: StaffDep,
    session: SessionDep,
    account: PropQ = None,
    statement: PropQ = None,
    state: ShortQ = None,
    direction: ShortQ = None,
    start: dt.date | None = None,
    end: dt.date | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict:
    f = _rl(account, statement, state, direction, start, end)
    return await reconciliation.lines(session, staff, f, limit=limit, offset=offset)


@router.get("/reconciliation/lines/export.csv")
async def reconciliation_lines_export(
    staff: StaffDep,
    session: SessionDep,
    request: Request,
    account: PropQ = None,
    statement: PropQ = None,
    state: ShortQ = None,
    direction: ShortQ = None,
    start: dt.date | None = None,
    end: dt.date | None = None,
) -> Response:
    f = _rl(account, statement, state, direction, start, end)
    data, name = await reconciliation.lines_csv(session, staff, f, ip=_ip(request))
    return _csv(data, name)


@router.get("/reconciliation/lines/{line_id}/candidates")
async def reconciliation_candidates(line_id: str, staff: StaffDep, session: SessionDep) -> dict:
    return await reconciliation.candidates(session, staff, line_id)


@router.post("/reconciliation/lines/{line_id}/{action}")
async def reconciliation_act(
    line_id: str, action: str, body: LineActionIn, staff: StaffDep, session: SessionDep
) -> dict:
    return await reconciliation.act(
        session,
        staff,
        line_id,
        action,
        target_type=body.target_type,
        target_id=body.target_id,
        other_line_id=body.other_line_id,
        text=body.text,
    )


@router.get("/reconciliation/differences")
async def reconciliation_differences(
    staff: StaffDep, session: SessionDep, account: PropQ = None, include_test: bool = False
) -> dict:
    return await reconciliation.differences(
        session, staff, account=account, include_test=include_test
    )


# ----------------------------------------------------------------------------- downloads (P5-1)


class ExportIn(BaseModel):
    address: str = Field(min_length=1, max_length=4200)
    file_format: str = Field(default="csv", max_length=8)
    columns: list[str] = Field(default_factory=list, max_length=80)
    pick_column: str | None = Field(default=None, max_length=120)
    pick_values: list[str] = Field(default_factory=list, max_length=5000)


@router.post("/exports")
async def export_request(
    body: ExportIn,
    staff: StaffDep,
    session: SessionDep,
    background: BackgroundTasks,
    request: Request,
) -> dict:
    job = await export_jobs.request(
        session,
        staff,
        address=body.address,
        file_format=body.file_format,
        columns=body.columns,
        pick_column=body.pick_column,
        pick_values=body.pick_values,
        ip=_ip(request),
    )
    background.add_task(export_jobs.run_due)
    return job


@router.get("/stats")
async def stats_overview(
    staff: StaffDep,
    session: SessionDep,
    start: Day = None,
    end: Day = None,
    include_test: bool = False,
) -> dict:
    return await stats.overview(session, staff, start=start, end=end, include_test=include_test)


@router.get("/stats/{key}")
async def stats_category(
    key: str,
    staff: StaffDep,
    session: SessionDep,
    start: Day = None,
    end: Day = None,
    include_test: bool = False,
    state: str | None = None,
    country: str | None = None,
    month: str | None = None,
) -> dict:
    return await stats.category(
        session,
        staff,
        key,
        start=start,
        end=end,
        include_test=include_test,
        state=state,
        country=country,
        month=month,
    )


@router.get("/stats/{key}/rows")
async def stats_rows(
    key: str,
    staff: StaffDep,
    session: SessionDep,
    state: str | None = None,
    country: str | None = None,
    month: str | None = None,
    start: Day = None,
    end: Day = None,
    include_test: bool = False,
    offset: int = 0,
) -> dict:
    return await stats.rows(
        session,
        staff,
        key,
        state=state,
        country=country,
        month=month,
        start=start,
        end=end,
        include_test=include_test,
        offset=offset,
    )


@router.get("/reports")
async def report_library(staff: StaffDep) -> dict:
    """S-46: the ready reports this role downloads."""
    return reports.library(staff)


class BuildIn(BaseModel):
    spec: dict[str, Any]
    name: str = Field(default="", max_length=120)


class BuildFileIn(BuildIn):
    file_format: str = Field(default="csv", max_length=8)


class TemplateFileIn(BaseModel):
    file_format: str = Field(default="csv", max_length=8)


class TemplateIn(BaseModel):
    name: str = Field(max_length=200)
    shared: bool = False
    spec: dict[str, Any]


@router.get("/builder")
async def builder_page(staff: StaffDep, session: SessionDep) -> dict:
    """S-47: the datasets this role builds on, and the templates."""
    return await builder.page(session, staff)


@router.post("/builder/preview")
async def builder_preview(body: BuildIn, staff: StaffDep, request: Request) -> dict:
    return await builder.preview(staff, body.spec, name=body.name, ip=_ip(request))


@router.post("/builder/download")
async def builder_download(
    body: BuildFileIn,
    staff: StaffDep,
    session: SessionDep,
    request: Request,
    background: BackgroundTasks,
) -> dict:
    job = await builder.download(
        session, staff, body.spec, file_format=body.file_format, name=body.name, ip=_ip(request)
    )
    background.add_task(export_jobs.run_due)
    return job


@router.post("/builder/templates")
async def builder_template_new(
    body: TemplateIn, staff: StaffDep, session: SessionDep, request: Request
) -> dict:
    return await builder.save(
        session, staff, name=body.name, spec=body.spec, shared=body.shared, ip=_ip(request)
    )


@router.put("/builder/templates/{template_id}")
async def builder_template_save(
    template_id: str, body: TemplateIn, staff: StaffDep, session: SessionDep, request: Request
) -> dict:
    return await builder.save(
        session,
        staff,
        name=body.name,
        spec=body.spec,
        shared=body.shared,
        template_id=template_id,
        ip=_ip(request),
    )


@router.delete("/builder/templates/{template_id}")
async def builder_template_delete(
    template_id: str, staff: StaffDep, session: SessionDep, request: Request
) -> dict:
    return await builder.delete(session, staff, template_id, ip=_ip(request))


@router.post("/builder/templates/{template_id}/preview")
async def builder_template_preview(
    template_id: str, staff: StaffDep, session: SessionDep, request: Request
) -> dict:
    """The template run again: its saved choices, under this person's rights now."""
    return await builder.run_template(session, staff, template_id, ip=_ip(request))


@router.post("/builder/templates/{template_id}/download")
async def builder_template_download(
    template_id: str,
    body: TemplateFileIn,
    staff: StaffDep,
    session: SessionDep,
    request: Request,
    background: BackgroundTasks,
) -> dict:
    job = await builder.download_template(
        session, staff, template_id, file_format=body.file_format, ip=_ip(request)
    )
    background.add_task(export_jobs.run_due)
    return job


class ScheduleIn(BaseModel):
    template_id: str = Field(max_length=64)
    frequency: str = Field(max_length=16)
    hour: int
    weekday: int | None = None
    month_day: int | None = None
    file_format: str = Field(default="xlsx", max_length=8)
    recipients: list[str] = Field(max_length=50)
    active: bool = True


@router.get("/schedules")
async def schedule_list(staff: StaffDep, session: SessionDep) -> dict:
    """S-48: my scheduled reports, the templates I can schedule, and who can receive them."""
    return await schedules.mine(session, staff)


@router.post("/schedules")
async def schedule_new(
    body: ScheduleIn, staff: StaffDep, session: SessionDep, request: Request
) -> dict:
    return await schedules.save(session, staff, body.model_dump(), ip=_ip(request))


@router.put("/schedules/{schedule_id}")
async def schedule_save(
    schedule_id: str, body: ScheduleIn, staff: StaffDep, session: SessionDep, request: Request
) -> dict:
    return await schedules.save(
        session, staff, body.model_dump(), schedule_id=schedule_id, ip=_ip(request)
    )


@router.get("/dictionary")
async def data_dictionary(staff: StaffDep, session: SessionDep) -> dict:
    return await dictionary.page(session, staff)


# ------------------------------------------------------------------- data quality (P5-7, S-51)
class CorrectionIn(BaseModel):
    record_id: str = Field(max_length=100)
    before: str | None = Field(default=None, max_length=500)
    after: str | None = Field(default=None, max_length=500)
    reason: str = Field(max_length=1000)


@router.get("/quality")
async def quality_overview(staff: StaffDep, session: SessionDep) -> dict:
    return await quality.overview(session, staff)


@router.get("/quality/export.csv")
async def quality_export(staff: StaffDep, session: SessionDep, request: Request) -> Response:
    data, name = await quality.export_csv(session, staff, ip=_ip(request))
    return _csv(data, name)


@router.get("/quality/corrections")
async def quality_corrections(staff: StaffDep, session: SessionDep) -> dict:
    return await quality.corrections(session, staff)


@router.get("/quality/{key}")
async def quality_records(key: str, staff: StaffDep, session: SessionDep) -> dict:
    return await quality.records(session, staff, key)


@router.post("/quality/{key}/corrections")
async def quality_record_correction(
    key: str, body: CorrectionIn, staff: StaffDep, session: SessionDep, request: Request
) -> dict:
    return await quality.record_correction(
        session,
        staff,
        key,
        record_id=body.record_id,
        before=body.before,
        after=body.after,
        reason=body.reason,
        ip=_ip(request),
    )


# --------------------------------------------- as at the end of a month (P5-8, S-52, DF-17)
@router.get("/history")
async def history_page(
    staff: StaffDep,
    session: SessionDep,
    kind: str = "holdings",
    as_of: str | None = None,
    include_test: bool = False,
) -> dict:
    return await history.page(session, staff, kind=kind, month=as_of, include_test=include_test)


@router.get("/history/export.csv")
async def history_export(
    staff: StaffDep,
    session: SessionDep,
    request: Request,
    kind: str = "holdings",
    as_of: str | None = None,
    include_test: bool = False,
) -> Response:
    """R-29: holdings, wallet balances or installment arrears at a month end."""
    data, name = await history.export_csv(
        session, staff, kind=kind, month=as_of, include_test=include_test, ip=_ip(request)
    )
    return _csv(data, name)


# --------------------------------- the executive dashboard (P6, S-01 … S-08, K-01 … K-27)
@router.get("/dashboard")
async def dashboard_screens(staff: StaffDep) -> dict:
    return kpis.screens(staff)


@router.get("/dashboard/{screen}")
async def dashboard_screen(
    screen: str,
    staff: StaffDep,
    session: SessionDep,
    start: Day = None,
    end: Day = None,
    include_test: bool = False,
) -> dict:
    return await kpis.screen(
        session, staff, screen, start=start, end=end, include_test=include_test
    )


@router.get("/kpis/{key}/records")
async def kpi_records(
    key: str,
    staff: StaffDep,
    session: SessionDep,
    start: Day = None,
    end: Day = None,
    include_test: bool = False,
    dim: str | None = None,
    value: str | None = None,
    offset: int = 0,
    limit: int = 50,
) -> dict:
    return await kpis.records(
        session,
        staff,
        key,
        start=start,
        end=end,
        include_test=include_test,
        dim=dim,
        dim_value=value,
        offset=offset,
        limit=limit,
    )


@router.get("/executive-summary/export.csv")
async def executive_summary_export(
    staff: StaffDep,
    session: SessionDep,
    request: Request,
    start: Day = None,
    end: Day = None,
    include_test: bool = False,
    property_country: str | None = None,
    investor_country: str | None = None,
) -> Response:
    """R-27: every indicator of the period beside the period before."""
    data, name = await kpis.summary_csv(
        session,
        staff,
        start=start,
        end=end,
        include_test=include_test,
        property_country=property_country,
        investor_country=investor_country,
        ip=_ip(request),
    )
    return _csv(data, name)


@router.get("/funding-pack/{version}/export.csv")
async def funding_pack_export(
    version: str,
    staff: StaffDep,
    session: SessionDep,
    request: Request,
    start: Day = None,
    end: Day = None,
    include_test: bool = False,
    property_country: str | None = None,
) -> Response:
    """R-25 / R-26: the funding pack, internal in detail or external in totals."""
    if version not in ("internal", "external"):
        raise AppError("NOT_FOUND", "There is no such funding pack.", status_code=404)
    data, name = await funding_pack.pack_csv(
        session,
        staff,
        external=version == "external",
        start=start,
        end=end,
        include_test=include_test,
        property_country=property_country,
        ip=_ip(request),
    )
    return _csv(data, name)


@router.get("/kpis/{key}/export.csv")
async def kpi_export(
    key: str,
    staff: StaffDep,
    session: SessionDep,
    request: Request,
    start: Day = None,
    end: Day = None,
    include_test: bool = False,
    dim: str | None = None,
    value: str | None = None,
) -> Response:
    data, name = await kpis.export_csv(
        session,
        staff,
        key,
        start=start,
        end=end,
        include_test=include_test,
        dim=dim,
        dim_value=value,
        ip=_ip(request),
    )
    return _csv(data, name)


class ScheduleActiveIn(BaseModel):
    active: bool


@router.put("/schedules/{schedule_id}/active")
async def schedule_active(
    schedule_id: str,
    body: ScheduleActiveIn,
    staff: StaffDep,
    session: SessionDep,
    request: Request,
) -> dict:
    return await schedules.set_active(
        session, staff, schedule_id, active=body.active, ip=_ip(request)
    )


@router.delete("/schedules/{schedule_id}")
async def schedule_delete(
    schedule_id: str, staff: StaffDep, session: SessionDep, request: Request
) -> dict:
    return await schedules.delete(session, staff, schedule_id, ip=_ip(request))


@router.get("/exports")
async def export_list(staff: StaffDep, session: SessionDep) -> dict:
    return await export_jobs.mine(session, staff)


class AgainIn(BaseModel):
    file_format: str = Field(default="csv", max_length=8)


@router.post("/exports/{job_id}/again")
async def export_again(
    job_id: str,
    body: AgainIn,
    staff: StaffDep,
    session: SessionDep,
    request: Request,
    background: BackgroundTasks,
) -> dict:
    """The same download again, with its filters, records and columns."""
    job = await export_jobs.again(
        session, staff, job_id, file_format=body.file_format, ip=_ip(request)
    )
    background.add_task(export_jobs.run_due)
    return job


class ApproveIn(BaseModel):
    note: str = Field(max_length=1000)


@router.post("/exports/{job_id}/approve")
async def export_approve(
    job_id: str, body: ApproveIn, staff: StaffDep, session: SessionDep, request: Request
) -> dict:
    """S-53: approve a prepared file; a copy is kept for good."""
    return await archive.approve(session, staff, job_id, note=body.note, ip=_ip(request))


@router.get("/archive")
async def archive_runs(staff: StaffDep, session: SessionDep) -> dict:
    return await archive.runs(session, staff)


@router.get("/archive/{run_id}/file")
async def archive_file(
    run_id: str, staff: StaffDep, session: SessionDep, request: Request
) -> Response:
    data, name, kind = await archive.file(session, staff, run_id, ip=_ip(request))
    return Response(
        content=data,
        media_type=kind,
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "Cache-Control": "no-store",
        },
    )


@router.post("/archive/{run_id}/check")
async def archive_check(
    run_id: str, staff: StaffDep, session: SessionDep, request: Request
) -> dict:
    """S-53: run the approved report again and compare its figures."""
    return await archive.check(session, staff, run_id, ip=_ip(request))


@router.get("/exports/{job_id}/file")
async def export_file(
    job_id: str, staff: StaffDep, session: SessionDep, request: Request
) -> Response:
    data, name, kind = await export_jobs.file(session, staff, job_id, ip=_ip(request))
    return Response(
        content=data,
        media_type=kind,
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "Cache-Control": "no-store",
        },
    )


@router.post("/exports/run")
async def export_run(_caller_: AdminOrCronDep) -> dict:
    """Cron: run the scheduled reports that are due (P5-5), prepare any download left waiting,
    and delete files past their days."""
    try:  # first: a scheduled report on the month that just ended reads its snapshot
        await history.run_monthly()  # the months that ended since the last kept (DF-17)
    except Exception:
        log.exception("cc.history.run_monthly_failed")
    ran = await schedules.run_due()
    try:
        await quality.run_daily()  # the day's data quality counts, kept once a day
    except Exception:  # never in the way of the downloads and schedules
        log.exception("cc.quality.run_daily_failed")
    try:  # the records' day: recurring expenses, renewal and rights expiry alerts
        from app.services.control import rec_daily

        await rec_daily.run_daily()
    except Exception:
        log.exception("cc.records.run_daily_failed")
    return {**(await export_jobs.run_due()), **ran}
