"""The operating result (client letter 2026-12-15, LNK-2 and LNK-3).

The approved definition, said on the page and in the file:

    operating result = platform revenue (K-19: the fees earned less the parts given away)
                     - expenses (approved, partly paid or paid)
                     - service providers' fees the platform bore that are not already in an
                       expense (refunds and reversals lower them; voided fees left out)

* Accrual basis: an expense counts on its date, a fee on its fee date. Cash basis: an expense
  counts by its payments, on the day paid; a fee when paid or deducted.
* Every amount is in USD at the rate kept on its record (its original currency and rate stay on
  it); one with no rate is not added and is listed as incomplete, with the expenses still waiting
  for approval and the fees that are estimates.
* By platform: an expense split over platforms counts its part; one not split counts on its
  platform. This platform's revenue is PropShare's; BRX's revenue is not recorded here.
* Promotions the platform bore are shown apart and are not in the result (a business call,
  as on the revenue screen).
"""

from __future__ import annotations

import datetime as dt
import decimal
import uuid
from typing import Any

from sqlalchemy import text as sql
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.services.control.access import Staff
from app.services.control.rec_common import CENT, as_uuid, choice, day, names, today
from app.services.revenue_service import EARNED, GIVEN_AWAY, PROMOTIONS

AREA = "costs"
BASES = ("accrual", "cash")
ZERO = decimal.Decimal("0.00")


def _kinds(kinds: tuple[str, ...]) -> list[str]:
    return list(kinds)


def _share(platform: uuid.UUID | None, alias: str = "x") -> str:
    """The part of an expense that is the platform's (1 with no platform asked)."""
    if platform is None:
        return "1"
    return (
        f"(CASE WHEN EXISTS (SELECT 1 FROM expense_allocations a WHERE a.expense_id = {alias}.id"
        " AND a.platform_id IS NOT NULL)"
        f" THEN coalesce((SELECT sum(a.amount) FROM expense_allocations a WHERE a.expense_id = {alias}.id"  # noqa: E501
        f" AND a.platform_id = :platform), 0) / nullif({alias}.total, 0)"
        f" ELSE CASE WHEN {alias}.platform_id = :platform THEN 1 ELSE 0 END END)"
    )


async def operating_result(
    session: AsyncSession, staff: Staff, f: dict[str, Any]
) -> dict[str, Any]:
    from app.services.control.money import _real_line

    staff.require(AREA)
    basis = choice(f.get("basis"), BASES, "Basis", "accrual")
    end = day(f.get("end"), "To") or today()
    start = day(f.get("start"), "From") or end.replace(day=1)
    if start > end:
        raise AppError("CC_BAD_DATE", "The period starts after it ends.", status_code=422)
    if (end - start).days > 3660:
        raise AppError("CC_BAD_DATE", "At most ten years at once.", status_code=422)
    platform = as_uuid(f.get("platform"), "Platform") if f.get("platform") else None
    plat_name = None
    if platform is not None:
        plat_name = (await names(session, {platform})).get(platform)
        if plat_name is None:
            raise AppError("CC_NOT_FOUND", "Platform not found.", status_code=404)
    key = None
    if platform is not None:
        key = await session.scalar(sql("SELECT key FROM cc_lists WHERE id = :p"), {"p": platform})
    p: dict[str, Any] = {
        "lo": dt.datetime.combine(start, dt.time(), dt.UTC),
        "hi": dt.datetime.combine(end + dt.timedelta(days=1), dt.time(), dt.UTC),
        "start": start,
        "end": end,
        "platform": platform,
        "net": _kinds(EARNED + GIVEN_AWAY),
        "promo": _kinds(PROMOTIONS),
    }
    real = _real_line(False)

    # revenue: this platform's only (PropShare), by kind
    revenue_rows: list[tuple[str, decimal.Decimal]] = []
    promotions = ZERO
    if platform is None or key == "propshare":
        revenue_rows = [
            (k, decimal.Decimal(v))
            for k, v in (
                await session.execute(
                    sql(
                        "SELECT e.fee_kind, sum(e.amount) FROM platform_revenue_entries e"
                        " WHERE e.occurred_at >= :lo AND e.occurred_at < :hi AND e.fee_kind = ANY(:net)"  # noqa: E501
                        f" AND {real} GROUP BY e.fee_kind ORDER BY e.fee_kind"
                    ),
                    p,
                )
            ).all()
        ]
        promotions = decimal.Decimal(
            await session.scalar(
                sql(
                    "SELECT coalesce(sum(e.amount), 0) FROM platform_revenue_entries e"
                    " WHERE e.occurred_at >= :lo AND e.occurred_at < :hi AND e.fee_kind = ANY(:promo)"  # noqa: E501
                    f" AND {real}"
                ),
                p,
            )
            or 0
        )
    revenue = sum((v for _k, v in revenue_rows), ZERO)

    share = _share(platform)
    if basis == "accrual":
        exp_sql = (
            "SELECT coalesce(c.name, 'Not set') AS category, c.name_ar AS category_ar,"
            f" sum(x.total_usd * {share}) AS usd, count(*) AS n"
            " FROM expenses x LEFT JOIN cc_lists c ON c.id = x.category_id"
            " WHERE x.status IN ('approved', 'partly_paid', 'paid') AND x.total_usd IS NOT NULL"
            " AND x.expense_date BETWEEN :start AND :end"
            " GROUP BY c.name, c.name_ar ORDER BY 3 DESC"
        )
        fee_sql_date = "f.fee_date BETWEEN :start AND :end"
    else:
        exp_sql = (
            "SELECT coalesce(c.name, 'Not set') AS category, c.name_ar AS category_ar,"
            f" sum(py.amount * x.fx_rate * {share}) AS usd, count(DISTINCT x.id) AS n"
            " FROM expense_payments py JOIN expenses x ON x.id = py.expense_id"
            " LEFT JOIN cc_lists c ON c.id = x.category_id"
            " WHERE x.fx_rate IS NOT NULL AND py.paid_on BETWEEN :start AND :end"
            " GROUP BY c.name, c.name_ar ORDER BY 3 DESC"
        )
        fee_sql_date = (
            "f.payment_status IN ('paid', 'deducted')"
            " AND coalesce(f.paid_date, f.fee_date) BETWEEN :start AND :end"
        )
    expenses = [
        {
            "category": {"name": r.category, "name_ar": r.category_ar},
            "usd": decimal.Decimal(r.usd or 0).quantize(CENT),
            "records": int(r.n),
        }  # noqa: E501
        for r in (await session.execute(sql(exp_sql), p)).all()
    ]
    expenses = [e for e in expenses if e["usd"] != 0 or platform is None]
    fee_platform = " AND f.platform_id = :platform" if platform is not None else ""
    fees = [
        {"provider": r.name, "usd": decimal.Decimal(r.usd or 0).quantize(CENT), "records": int(r.n)}
        for r in (
            await session.execute(
                sql(
                    "SELECT pr.name, sum(CASE WHEN f.kind IN ('refund', 'reversal')"
                    " THEN -f.total_usd ELSE f.total_usd END) AS usd, count(*) AS n"
                    " FROM provider_fees f JOIN providers pr ON pr.id = f.provider_id"
                    " WHERE f.void_reason IS NULL AND f.total_usd IS NOT NULL"
                    " AND f.expense_id IS NULL AND f.borne_by = 'platform' AND "
                    + fee_sql_date
                    + fee_platform
                    + " GROUP BY pr.name ORDER BY 2 DESC"
                ),
                p,
            )
        ).all()
    ]
    exp_total = sum((e["usd"] for e in expenses), ZERO)
    fee_total = sum((x["usd"] for x in fees), ZERO)
    result = (revenue - exp_total - fee_total).quantize(CENT)

    # what is not complete: no rate, waiting for approval, estimates
    plat_exp = "" if platform is None else f" AND {share} > 0"
    no_rate_exp = [
        {"id": str(r.id), "ref": r.ref, "currency": r.currency, "total": str(r.total)}
        for r in (
            await session.execute(
                sql(
                    "SELECT x.id, x.ref, x.currency, x.total FROM expenses x"
                    " WHERE x.status IN ('approved', 'partly_paid', 'paid') AND x.fx_rate IS NULL"
                    " AND x.expense_date BETWEEN :start AND :end" + plat_exp + " ORDER BY x.ref"
                ),
                p,
            )
        ).all()
    ]
    waiting = [
        {
            "id": str(r.id),
            "ref": r.ref,
            "status": r.status,
            "currency": r.currency,
            "total": str(r.total),
        }  # noqa: E501
        for r in (
            await session.execute(
                sql(
                    "SELECT x.id, x.ref, x.status, x.currency, x.total FROM expenses x"
                    " WHERE x.status IN ('draft', 'in_review')"
                    " AND x.expense_date BETWEEN :start AND :end" + plat_exp + " ORDER BY x.ref"
                ),
                p,
            )
        ).all()
    ]
    fee_rows = (
        await session.execute(
            sql(
                "SELECT f.id, f.ref, f.currency, f.total, f.total_usd IS NULL AS no_rate,"
                " f.estimated"
                " FROM provider_fees f WHERE f.void_reason IS NULL AND f.expense_id IS NULL"
                " AND f.borne_by = 'platform' AND f.fee_date BETWEEN :start AND :end"
                + fee_platform
                + " AND (f.total_usd IS NULL OR f.estimated) ORDER BY f.ref"
            ),
            p,
        )
    ).all()
    return {
        "basis": basis,
        "start": start.isoformat(),
        "end": end.isoformat(),
        "currency": "USD",
        "platform": plat_name,
        "revenue_included": platform is None or key == "propshare",
        "revenue": {
            "usd": str(revenue.quantize(CENT)),
            "by_kind": [{"kind": k, "usd": str(v.quantize(CENT))} for k, v in revenue_rows],
        },  # noqa: E501
        "promotions_usd": str(promotions.quantize(CENT)),
        "expenses": {
            "usd": str(exp_total),
            "by_category": [{**e, "usd": str(e["usd"])} for e in expenses],
        },  # noqa: E501
        "fees": {"usd": str(fee_total), "by_provider": [{**x, "usd": str(x["usd"])} for x in fees]},
        "result_usd": str(result),
        "incomplete": {
            "expenses_without_rate": no_rate_exp,
            "expenses_waiting_approval": waiting,
            "fees_without_rate": [
                {"id": str(r.id), "ref": r.ref, "currency": r.currency, "total": str(r.total)}
                for r in fee_rows
                if r.no_rate
            ],  # noqa: E501
            "fees_estimated": [
                {"id": str(r.id), "ref": r.ref, "currency": r.currency, "total": str(r.total)}
                for r in fee_rows
                if r.estimated and not r.no_rate
            ],  # noqa: E501
        },
        "definition": (
            "Operating result = platform revenue (the fees earned less the parts given away)"
            " - approved expenses - the service providers' fees the platform bore that are not"
            " in an expense. Promotions are shown apart and are not in it."
        ),
    }


HEADER = ["Line", "Group", "Records", "Amount (USD)"]


async def export_result(
    session: AsyncSession, staff: Staff, f: dict[str, Any], ip: str | None
) -> tuple[bytes, str]:  # noqa: E501
    from app.services.control.export import csv_download
    from app.services.control.rec_expenses import filters_text

    staff.require_export(AREA)
    d = await operating_result(session, staff, f)
    rows: list[list[Any]] = [["Revenue", k["kind"], "", k["usd"]] for k in d["revenue"]["by_kind"]]
    rows.append(["Revenue", "Total", "", d["revenue"]["usd"]])
    rows += [
        ["Expenses", e["category"]["name"], e["records"], "-" + e["usd"]]
        for e in d["expenses"]["by_category"]
    ]  # noqa: E501
    rows.append(["Expenses", "Total", "", "-" + d["expenses"]["usd"]])
    rows += [
        ["Service providers' fees", x["provider"], x["records"], "-" + x["usd"]]
        for x in d["fees"]["by_provider"]
    ]  # noqa: E501
    rows.append(["Service providers' fees", "Total", "", "-" + d["fees"]["usd"]])
    rows.append(["Operating result", d["basis"] + " basis", "", d["result_usd"]])
    rows.append(["Promotions (not in the result)", "", "", d["promotions_usd"]])
    inc = d["incomplete"]
    for label, items in (
        ("Incomplete: expenses without a rate", inc["expenses_without_rate"]),
        ("Incomplete: expenses waiting for approval", inc["expenses_waiting_approval"]),
        ("Incomplete: fees without a rate", inc["fees_without_rate"]),
        ("Incomplete: fees that are estimates", inc["fees_estimated"]),
    ):
        rows += [[label, i["ref"], "", f"{i['total']} {i['currency']}"] for i in items]
    words = f"{d['start']} to {d['end']}; {d['basis']} basis; platform: {d['platform']['name'] if d['platform'] else 'all'}; {filters_text(f)}"  # noqa: E501
    return await csv_download(
        session,
        staff,
        list_key="records_operating_result",
        title="Operating result (USD): " + d["definition"],
        entity_type="cc_expense",
        filters_text=words,
        header=HEADER,
        rows=rows,
        ip=ip,
    )
