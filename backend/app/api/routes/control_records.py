"""Control Center API, the records sections (client letter 2026-12-15): /api/v1/cc/records/*.

Same rules as the rest of the Control Center (``StaffDep``: staff only, two-factor sign-in, rights
per area read on every request). Areas: ``costs`` (expenses, providers, fees), ``tech`` (assets,
renewals), ``rights`` (rights and their documents).

GET  /records/setup              lists, settings, staff to name, what this person may do
POST /records/lists              add a list entry; PATCH /records/lists/{id} rename or turn off
PATCH /records/settings          entry kept apart from approval, alert days
GET  /records/fx                 exchange rates; POST adds one
GET  /records/providers          providers (+ POST); GET/PATCH /records/providers/{id};
                                 POST /records/providers/{id}/rates
GET  /records/files/{section}/{record_id}    a record's documents, every version (+ POST upload)
GET  /records/file/{id}/preview | /download   open one (logged); POST /records/file/{id}/review
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, File, Form, Request, Response, UploadFile

from app.api.deps import SessionDep
from app.core.errors import AppError
from app.services.control import (
    rec_assets,
    rec_common,
    rec_expenses,
    rec_fees,
    rec_files,
    rec_providers,
    rec_report,
    rec_rights,
)
from app.services.control.access import StaffDep

router = APIRouter(prefix="/api/v1/cc/records", tags=["control-center"])

Body = dict[str, Any]


def _ip(request: Request) -> str | None:
    return request.client.host if request.client else None


@router.get("/setup")
async def setup(staff: StaffDep, session: SessionDep) -> dict:
    return {
        "lists": await rec_common.lists(session, staff),
        "settings": await rec_common.settings_view(session, staff),
        "people": await rec_common.staff_people(session, staff),
        "doc_types": rec_files.DOC_TYPES,
        "revenue_kinds": rec_providers.REVENUE_KINDS,
    }


@router.post("/lists")
async def add_list_entry(
    body: Body, staff: StaffDep, session: SessionDep, request: Request
) -> dict:
    return await rec_common.add_list_entry(session, staff, body, _ip(request))


@router.patch("/lists/{entry_id}")
async def update_list_entry(
    entry_id: str, body: Body, staff: StaffDep, session: SessionDep, request: Request
) -> dict:
    return await rec_common.update_list_entry(session, staff, entry_id, body, _ip(request))


@router.patch("/settings")
async def update_settings(
    body: Body, staff: StaffDep, session: SessionDep, request: Request
) -> dict:
    return await rec_common.update_settings(session, staff, body, _ip(request))


@router.get("/fx")
async def fx_rates(staff: StaffDep, session: SessionDep) -> list[dict]:
    return await rec_common.rates(session, staff)


@router.post("/fx")
async def add_fx_rate(body: Body, staff: StaffDep, session: SessionDep, request: Request) -> dict:
    return await rec_common.add_rate(session, staff, body, _ip(request))


@router.get("/providers")
async def providers(staff: StaffDep, session: SessionDep) -> list[dict]:
    return await rec_providers.providers(session, staff)


@router.post("/providers")
async def add_provider(body: Body, staff: StaffDep, session: SessionDep, request: Request) -> dict:
    return await rec_providers.create(session, staff, body, _ip(request))


@router.get("/providers/{provider_id}")
async def provider(provider_id: str, staff: StaffDep, session: SessionDep) -> dict:
    return await rec_providers.provider(session, staff, provider_id)


@router.patch("/providers/{provider_id}")
async def update_provider(
    provider_id: str, body: Body, staff: StaffDep, session: SessionDep, request: Request
) -> dict:
    return await rec_providers.update(session, staff, provider_id, body, _ip(request))


@router.post("/providers/{provider_id}/rates")
async def add_provider_rate(
    provider_id: str, body: Body, staff: StaffDep, session: SessionDep, request: Request
) -> dict:
    return await rec_providers.add_rate(session, staff, provider_id, body, _ip(request))


# --- documents ------------------------------------------------------------------------------- #
@router.get("/files/{section}/{record_id}")
async def record_files(
    section: str, record_id: str, staff: StaffDep, session: SessionDep
) -> list[dict]:
    if section not in rec_files.SECTION_AREA:
        raise AppError("CC_NOT_FOUND", "Record not found.", status_code=404)
    rec = await rec_files.record_of(session, section, record_id)
    return await rec_files.files_of(session, staff, section, rec.id)


@router.post("/files/{section}/{record_id}")
async def upload_file(
    section: str,
    record_id: str,
    staff: StaffDep,
    session: SessionDep,
    request: Request,
    file: Annotated[UploadFile, File()],
    doc_type: Annotated[str, Form()] = "other",
    title: Annotated[str | None, Form()] = None,
    doc_number: Annotated[str | None, Form()] = None,
    doc_date: Annotated[str | None, Form()] = None,
    expires_on: Annotated[str | None, Form()] = None,
    note: Annotated[str | None, Form()] = None,
    replaces: Annotated[str | None, Form()] = None,
    payment_id: Annotated[str | None, Form()] = None,
) -> dict:
    data = await file.read(rec_files.MAX_BYTES + 1)
    return await rec_files.upload(
        session,
        staff,
        section=section,
        record_id=record_id,
        filename=file.filename,
        data=data,
        meta={
            "doc_type": doc_type,
            "title": title,
            "doc_number": doc_number,
            "doc_date": doc_date,
            "expires_on": expires_on,
            "note": note,
            "replaces": replaces,
            "payment_id": payment_id,
        },
        ip=_ip(request),
    )


@router.get("/file/{file_id}/preview")
async def preview_file(
    file_id: str, staff: StaffDep, session: SessionDep, request: Request
) -> Response:
    data, ctype, disp = await rec_files.open_file(
        session, staff, file_id, download=False, ip=_ip(request)
    )
    return Response(
        data,
        media_type=ctype,
        headers={
            "Content-Disposition": disp,
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": (
                "default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'"
            ),
            "Cache-Control": "no-store",
        },
    )


@router.get("/file/{file_id}/download")
async def download_file(
    file_id: str, staff: StaffDep, session: SessionDep, request: Request
) -> Response:
    data, ctype, disp = await rec_files.open_file(
        session, staff, file_id, download=True, ip=_ip(request)
    )
    return Response(
        data,
        media_type=ctype,
        headers={
            "Content-Disposition": disp,
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
    )


@router.post("/file/{file_id}/review")
async def review_file(
    file_id: str, body: Body, staff: StaffDep, session: SessionDep, request: Request
) -> dict:
    return await rec_files.review(session, staff, file_id, body, _ip(request))


# --- expenses (R1) --------------------------------------------------------------------------- #
def _csv(data: bytes, name: str) -> Response:
    return Response(
        content=data,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "Cache-Control": "no-store",
        },
    )


def _q(request: Request) -> dict[str, Any]:
    return dict(request.query_params)


@router.get("/expenses")
async def expenses(staff: StaffDep, session: SessionDep, request: Request) -> dict:
    f = _q(request)
    return await rec_expenses.listing(
        session, staff, f, int(f.pop("limit", 100) or 100), int(f.pop("offset", 0) or 0)
    )


@router.get("/expenses/export.csv")
async def expenses_export(staff: StaffDep, session: SessionDep, request: Request) -> Response:
    return _csv(*await rec_expenses.export_list(session, staff, _q(request), _ip(request)))


@router.get("/expenses/payments.csv")
async def expense_payments_export(
    staff: StaffDep, session: SessionDep, request: Request
) -> Response:
    return _csv(*await rec_expenses.export_payments(session, staff, _q(request), _ip(request)))


@router.get("/expenses/summary")
async def expenses_summary(staff: StaffDep, session: SessionDep, request: Request) -> dict:
    f = _q(request)
    return await rec_expenses.summary(session, staff, f, f.get("by") or "category")


@router.get("/expenses/summary.csv")
async def expenses_summary_export(
    staff: StaffDep, session: SessionDep, request: Request
) -> Response:
    return _csv(*await rec_expenses.export_summary(session, staff, _q(request), _ip(request)))


@router.get("/expenses/templates")
async def expense_templates(staff: StaffDep, session: SessionDep) -> list[dict]:
    return await rec_expenses.templates(session, staff)


@router.post("/expenses/templates")
async def add_expense_template(
    body: Body, staff: StaffDep, session: SessionDep, request: Request
) -> dict:
    return await rec_expenses.save_template(session, staff, None, body, _ip(request))


@router.patch("/expenses/templates/{template_id}")
async def update_expense_template(
    template_id: str, body: Body, staff: StaffDep, session: SessionDep, request: Request
) -> dict:
    return await rec_expenses.save_template(session, staff, template_id, body, _ip(request))


@router.post("/expenses")
async def add_expense(body: Body, staff: StaffDep, session: SessionDep, request: Request) -> dict:
    return await rec_expenses.create_view(session, staff, body, _ip(request))


@router.get("/expenses/{expense_id}")
async def expense(expense_id: str, staff: StaffDep, session: SessionDep) -> dict:
    return await rec_expenses.expense(session, staff, expense_id)


@router.patch("/expenses/{expense_id}")
async def update_expense(
    expense_id: str, body: Body, staff: StaffDep, session: SessionDep, request: Request
) -> dict:
    return await rec_expenses.update(session, staff, expense_id, body, _ip(request))


@router.post("/expenses/{expense_id}/{step}")
async def expense_step(
    expense_id: str, step: str, body: Body, staff: StaffDep, session: SessionDep, request: Request
) -> dict:
    ip = _ip(request)
    if step == "submit":
        return await rec_expenses.submit(session, staff, expense_id, ip)
    if step == "approve":
        return await rec_expenses.approve(session, staff, expense_id, ip)
    if step == "reject":
        return await rec_expenses.reject(session, staff, expense_id, body.get("reason"), ip)
    if step == "cancel":
        return await rec_expenses.cancel(session, staff, expense_id, body.get("reason"), ip)
    if step == "draft":
        return await rec_expenses.to_draft(session, staff, expense_id, ip)
    if step == "payments":
        return await rec_expenses.add_payment(session, staff, expense_id, body, ip)
    if step == "reverse-payment":
        return await rec_expenses.reverse_payment(
            session, staff, expense_id, body.get("payment_id"), body.get("reason"), ip
        )
    raise AppError("CC_NOT_FOUND", "Unknown step.", status_code=404)


# --- provider fees (R2) ---------------------------------------------------------------------- #
@router.get("/fees")
async def fees(staff: StaffDep, session: SessionDep, request: Request) -> dict:
    f = _q(request)
    return await rec_fees.listing(
        session, staff, f, int(f.pop("limit", 100) or 100), int(f.pop("offset", 0) or 0)
    )


@router.get("/fees/export.csv")
async def fees_export(staff: StaffDep, session: SessionDep, request: Request) -> Response:
    return _csv(*await rec_fees.export_list(session, staff, _q(request), _ip(request)))


@router.get("/fees/costs")
async def fee_costs(staff: StaffDep, session: SessionDep, request: Request) -> dict:
    return await rec_fees.cost_report(session, staff, _q(request))


@router.get("/fees/costs.csv")
async def fee_costs_export(staff: StaffDep, session: SessionDep, request: Request) -> Response:
    return _csv(*await rec_fees.export_costs(session, staff, _q(request), _ip(request)))


@router.get("/fees/template.csv")
async def fee_template(staff: StaffDep) -> Response:
    staff.require("costs")
    return _csv(rec_fees.template_csv(), "provider-fees-template.csv")


@router.post("/fees/import")
async def fee_import(
    staff: StaffDep,
    session: SessionDep,
    request: Request,
    file: Annotated[UploadFile, File()],
    commit: Annotated[bool, Form()] = False,
) -> dict:
    data = await file.read(5 * 1024 * 1024 + 1)
    return await rec_fees.import_file(
        session, staff, file.filename or "", data, commit=commit, ip=_ip(request)
    )


@router.post("/fees/stripe")
async def fee_stripe(body: Body, staff: StaffDep, session: SessionDep, request: Request) -> dict:
    return await rec_fees.import_stripe(session, staff, body, _ip(request))


@router.post("/fees/estimate/{provider}")
async def fee_estimate(
    provider: str, body: Body, staff: StaffDep, session: SessionDep, request: Request
) -> dict:
    if provider == "nowpayments":
        return await rec_fees.estimate_nowpayments(session, staff, body, _ip(request))
    if provider == "sumsub":
        return await rec_fees.estimate_sumsub(session, staff, body, _ip(request))
    raise AppError("CC_NOT_FOUND", "No estimate for that provider.", status_code=404)


@router.post("/fees/post")
async def fee_post(body: Body, staff: StaffDep, session: SessionDep, request: Request) -> dict:
    return await rec_fees.post_to_expense(session, staff, body, _ip(request))


@router.post("/fees")
async def add_fee(body: Body, staff: StaffDep, session: SessionDep, request: Request) -> dict:
    return await rec_fees.create(session, staff, body, _ip(request))


@router.get("/fees/{fee_id}")
async def fee(fee_id: str, staff: StaffDep, session: SessionDep) -> dict:
    return await rec_fees.fee(session, staff, fee_id)


@router.patch("/fees/{fee_id}")
async def update_fee(
    fee_id: str, body: Body, staff: StaffDep, session: SessionDep, request: Request
) -> dict:
    return await rec_fees.update(session, staff, fee_id, body, _ip(request))


@router.post("/fees/{fee_id}/void")
async def void_fee(
    fee_id: str, body: Body, staff: StaffDep, session: SessionDep, request: Request
) -> dict:
    return await rec_fees.void(session, staff, fee_id, body.get("reason"), _ip(request))


# --- technical assets and renewals (R3) ------------------------------------------------------ #
@router.get("/assets")
async def assets(staff: StaffDep, session: SessionDep, request: Request) -> dict:
    f = _q(request)
    return await rec_assets.listing(
        session, staff, f, int(f.pop("limit", 200) or 200), int(f.pop("offset", 0) or 0)
    )


@router.get("/assets/export.csv")
async def assets_export(staff: StaffDep, session: SessionDep, request: Request) -> Response:
    return _csv(*await rec_assets.export_list(session, staff, _q(request), _ip(request)))


@router.get("/assets/renewals")
async def asset_renewals(staff: StaffDep, session: SessionDep, request: Request) -> dict:
    return await rec_assets.renewals(session, staff, _q(request))


@router.get("/assets/renewals.csv")
async def asset_renewals_export(staff: StaffDep, session: SessionDep, request: Request) -> Response:
    return _csv(*await rec_assets.export_renewals(session, staff, _q(request), _ip(request)))


@router.get("/assets/commitments")
async def asset_commitments(staff: StaffDep, session: SessionDep) -> dict:
    return await rec_assets.commitments(session, staff)


@router.post("/assets/prefill")
async def asset_prefill(staff: StaffDep, session: SessionDep, request: Request) -> dict:
    return await rec_assets.prefill(session, staff, _ip(request))


@router.post("/assets")
async def add_asset(body: Body, staff: StaffDep, session: SessionDep, request: Request) -> dict:
    return await rec_assets.create(session, staff, body, _ip(request))


@router.get("/assets/{asset_id}")
async def asset(asset_id: str, staff: StaffDep, session: SessionDep) -> dict:
    return await rec_assets.asset(session, staff, asset_id)


@router.patch("/assets/{asset_id}")
async def update_asset(
    asset_id: str, body: Body, staff: StaffDep, session: SessionDep, request: Request
) -> dict:
    return await rec_assets.update(session, staff, asset_id, body, _ip(request))


@router.post("/assets/{asset_id}/secret")
async def asset_secret(
    asset_id: str, staff: StaffDep, session: SessionDep, request: Request
) -> dict:
    return await rec_assets.reveal_secret(session, staff, asset_id, _ip(request))


@router.patch("/renewals/{renewal_id}")
async def update_renewal(
    renewal_id: str, body: Body, staff: StaffDep, session: SessionDep, request: Request
) -> dict:
    return await rec_assets.update_renewal(session, staff, renewal_id, body, _ip(request))


@router.post("/renewals/{renewal_id}/done")
async def renewal_done(
    renewal_id: str, body: Body, staff: StaffDep, session: SessionDep, request: Request
) -> dict:
    return await rec_assets.renewal_done(session, staff, renewal_id, body, _ip(request))


@router.post("/renewals/{renewal_id}/cancel")
async def renewal_cancel(
    renewal_id: str, body: Body, staff: StaffDep, session: SessionDep, request: Request
) -> dict:
    return await rec_assets.renewal_cancel(session, staff, renewal_id, body, _ip(request))


# --- ownership, rights and documents (R4) ---------------------------------------------------- #
@router.get("/rights")
async def rights(staff: StaffDep, session: SessionDep, request: Request) -> dict:
    f = _q(request)
    return await rec_rights.listing(
        session, staff, f, int(f.pop("limit", 200) or 200), int(f.pop("offset", 0) or 0)
    )


@router.get("/rights/overview")
async def rights_overview(staff: StaffDep, session: SessionDep) -> dict:
    return await rec_rights.overview(session, staff)


@router.get("/rights/export.csv")
async def rights_export(staff: StaffDep, session: SessionDep, request: Request) -> Response:
    return _csv(*await rec_rights.export_statement(session, staff, _q(request), _ip(request)))


@router.post("/rights/package")
async def rights_package(
    body: Body, staff: StaffDep, session: SessionDep, request: Request
) -> Response:
    data, name = await rec_rights.package(session, staff, body, _ip(request))
    return Response(
        content=data,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "Cache-Control": "no-store",
        },
    )


@router.post("/rights")
async def add_right(body: Body, staff: StaffDep, session: SessionDep, request: Request) -> dict:
    return await rec_rights.create(session, staff, body, _ip(request))


@router.get("/rights/{right_id}")
async def right(right_id: str, staff: StaffDep, session: SessionDep) -> dict:
    return await rec_rights.right(session, staff, right_id)


@router.patch("/rights/{right_id}")
async def update_right(
    right_id: str, body: Body, staff: StaffDep, session: SessionDep, request: Request
) -> dict:
    return await rec_rights.update(session, staff, right_id, body, _ip(request))


@router.post("/rights/{right_id}/send-for-review")
async def right_send_for_review(
    right_id: str, body: Body, staff: StaffDep, session: SessionDep, request: Request
) -> dict:
    return await rec_rights.send_for_review(session, staff, right_id, body, _ip(request))


@router.post("/rights/{right_id}/review")
async def right_review(
    right_id: str, body: Body, staff: StaffDep, session: SessionDep, request: Request
) -> dict:
    return await rec_rights.record_review(session, staff, right_id, body, _ip(request))


# --- the operating result (R5) --------------------------------------------------------------- #
@router.get("/result")
async def operating_result(staff: StaffDep, session: SessionDep, request: Request) -> dict:
    return await rec_report.operating_result(session, staff, _q(request))


@router.get("/result.csv")
async def operating_result_export(
    staff: StaffDep, session: SessionDep, request: Request
) -> Response:
    return _csv(*await rec_report.export_result(session, staff, _q(request), _ip(request)))
